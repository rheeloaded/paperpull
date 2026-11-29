"""The Documents page read and pressed in a real browser.

The page here is built the way Marcus builds its own, as it was read on
2026-11: two tabs, a panel with one table (role=grid), a "Date Range"
widget that is an input over a listbox of years, and a notice in place of
the table for a year with no statement. A year's rows are drawn a moment
after the year is chosen, and until then the panel still holds what the
year before it showed, a notice of no documents included.

Every page here is made up and served from memory, every account, date and
address is invented, and every other request is refused, so nothing leaves
this machine.
"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401,E402  binds this provider's AppSpec
import marcus_site as site  # noqa: E402
from paperpull_core import delivery, identity, pressing  # noqa: E402
from paperpull_core.testkit import text_pdf  # noqa: E402

DOC = site.BASE + "/api/invented/document/"


def _statement(period, account="1111"):
    return text_pdf(["Marcus by Goldman Sachs", "Online Savings Account",
                     "Account ending in %s" % account,
                     "Statement Period %s" % period])


# Each row is dated the day after the period its statement prints, the
# row of 01/01/2026 holding December's statement, as the site's do. Two
# accounts' statements of one day differ by the account they name.
PDFS = {"1": _statement("01/01/2026 to 01/31/2026"),
        "2": _statement("12/01/2025 to 12/31/2025"),
        "3": _statement("11/01/2025 to 11/30/2025"),
        "4": _statement("11/01/2025 to 11/30/2025", "2222")}
PDF = PDFS["4"]

PAGE = """<!doctype html><html><body>
<style>.hidden { display: none; }</style>
<h1>Documents</h1>
<button role="tab" data-testid="statements_statements" id="statements"
        aria-selected="true" aria-controls="statements-tab">Account Statements</button>
<button role="tab" data-testid="statements_taxDocuments" id="taxDocuments"
        aria-selected="false">Tax Forms</button>
<div data-testid="statements_selectStatementDate_drop_down">
  <label for="selectStatementDate">Date Range</label>
  <input id="selectStatementDate" readonly value="2026"
         aria-controls="selectStatementDate-listbox" aria-expanded="false">
  <ul id="selectStatementDate-listbox" role="listbox" class="hidden">
    <li role="option" aria-selected="true"><span>2026</span></li>
    <li role="option" aria-selected="false"><span>2025</span></li>
    <li role="option" aria-selected="false"><span>2024</span></li>
    <li role="option" aria-selected="false"><span>2023</span></li>
  </ul>
  <select aria-hidden="true"><option>2026</option></select>
</div>
<section role="tabpanel" data-testid="statements_statements_tab"
         id="statements-tab"><div id="statements-content"></div></section>
<section role="tabpanel" data-testid="statements_taxDocuments_tab" class="hidden">
  <table role="grid"><tbody><tr role="row"><td>****1111</td><td>1099-INT</td>
  <td><a data-testid="download_99" href="https://www.marcus.com/api/invented/tax/99">01/31/2026</a></td>
  </tr></tbody></table></section>
<script>
const DOC = '%s';
const YEARS = {
  '2026': [['****1111', 'Online Savings', '02/01/2026', 1],
           ['****1111', 'Online Savings', '01/01/2026', 2]],
  '2025': [['****1111', 'Online Savings', '12/01/2025', 3],
           ['****2222', 'Online Savings', '12/01/2025', 4]],
  '2024': [],
  '2023': [],
};
const panel = document.getElementById('statements-content');
const input = document.getElementById('selectStatementDate');
const list = document.getElementById('selectStatementDate-listbox');
const picker = document.querySelector('[data-testid="statements_selectStatementDate_drop_down"]');
const helper = picker.querySelector('select');
// With PICKER_INSIDE the picker sits in the tab panel, above the table.
if (window.PICKER_INSIDE) panel.parentElement.insertBefore(picker, panel);
function draw(year) {
  const rows = YEARS[year];
  if (!rows.length) {
    // A notice already drawn is kept as it is, the way a page that
    // draws only what changed keeps it, so nothing in the panel moves.
    if (panel.querySelector('p.empty')) return;
    panel.innerHTML = '<p class="empty">No documents found for this time frame.</p>';
    return;
  }
  panel.innerHTML = '<table role="grid"><tbody>' + rows.map(r =>
    '<tr role="row"><td>' + r[0] + '</td><td>' + r[1] + '</td><td>' +
    '<a data-testid="download_' + r[3] + '" href="' + DOC + r[3] +
    '?accountId=invented&fromDate=2025-11-01&toDate=2025-11-30">' + r[2] +
    '</a></td></tr>').join('') + '</tbody></table>';
}
input.addEventListener('click', () => list.classList.toggle('hidden'));
for (const li of list.querySelectorAll('li')) {
  li.addEventListener('click', () => {
    for (const o of list.querySelectorAll('li')) o.setAttribute('aria-selected', 'false');
    li.setAttribute('aria-selected', 'true');
    input.value = li.textContent.trim();
    list.classList.add('hidden');
    // The helper holds the chosen year and no other, drawn again.
    helper.innerHTML = '<option>' + input.value + '</option>';
    // The year's rows come a moment later. Until then the panel holds
    // what it held, as the site's does.
    const year = li.textContent.trim();
    const wait = (window.DELAYS || {})[year];
    setTimeout(() => draw(year), wait === undefined ? 600 : wait);
  });
}
// The year on show is drawn at once, later (FIRST_DRAW_MS), or never (-1).
const first = window.FIRST_DRAW_MS;
if (first === undefined) draw('2026');
else if (first >= 0) setTimeout(() => draw('2026'), first);
</script></body></html>""" % DOC


@pytest.fixture()
def marcus():
    pw = pytest.importorskip("playwright.sync_api")
    try:
        driver = pw.sync_playwright().start()
        browser = driver.chromium.launch(
            headless=True, args=["--host-resolver-rules=MAP * ~NOTFOUND"])
    except Exception as e:
        pytest.skip("no browser to drive: %s" % e)
    asked = []

    def document(route):
        which = route.request.url.split("?")[0].rsplit("/", 1)[-1]
        asked.append(which)
        route.fulfill(status=200, content_type="application/pdf", body=PDFS[which],
                      headers={"content-disposition":
                               'attachment; filename="invented.pdf"'})

    ctx = browser.new_context(accept_downloads=True)
    ctx.route("**/*", lambda r: r.abort())
    ctx.route(site.DOCUMENTS_URL, lambda r: r.fulfill(
        status=200, content_type="text/html", body=PAGE))
    ctx.route(DOC + "*", document)
    page = ctx.new_page()
    page.goto(site.DOCUMENTS_URL)
    yield SimpleNamespace(page=page, ctx=ctx, asked=asked)
    browser.close()
    driver.stop()


def test_the_page_is_read_as_a_signed_in_documents_page(marcus):
    assert site.goto_documents(marcus.page)
    assert not site.looks_signed_out(marcus.page)
    assert site.detect_security_challenge(marcus.page) is None
    assert site._shown_year(marcus.page) == "2026"
    assert site._year_options(marcus.page) == ["2026", "2025", "2024", "2023"]


def test_every_year_is_listed_and_an_empty_year_is_not_a_stop(marcus):
    docs = site.collect_download_docs(marcus.page)
    assert [(d.date_text, d.account) for d in docs] == [
        ("2026-02-01", "x1111"), ("2026-01-01", "x1111"),
        ("2025-12-01", "x1111"), ("2025-12-01", "x2222")]
    assert site._shown_year(marcus.page) == "2023"
    assert not marcus.asked, "listing asked for a document"
    assert not any("1099" in d.title or d.date_text == "2026-01-31"
                   for d in docs), "the Tax Forms panel was read"


def test_a_year_with_rows_is_not_read_as_empty_from_the_notice_before_it(marcus):
    """After an empty year the panel still says no documents for a moment.
    That notice is the year before's, and the rows are waited for."""
    site.collect_download_docs(marcus.page)            # ends on an empty year
    assert site._says_empty(marcus.page)
    assert site._select_year(marcus.page, "2025")
    assert [r.date for r in site._rows(marcus.page)] == ["2025-12-01"] * 2


def test_a_year_out_of_scope_is_never_selected(marcus):
    docs = site.collect_download_docs(marcus.page, keep=lambda y: False)
    assert [d.date_text for d in docs] == ["2026-02-01", "2026-01-01"]
    assert site._shown_year(marcus.page) == "2026"


def test_a_statement_of_another_year_is_found_pressed_once_and_saved(
        marcus, tmp_path):
    """Of two accounts with a statement of one day, the one asked for."""
    request = site.statement_request(marcus.page, "2025-12-01", "x2222")
    assert request is not None, "the row and its link were found"
    out = tmp_path / "Statements" / "2025-12-01 Marcus Statement.pdf"
    out.parent.mkdir(parents=True)
    got = delivery.deliver(marcus.page, request, out,
                           is_safe_url=site.is_safe_url, settle_ms=5000,
                           strict=False)
    assert (got.outcome, got.mechanism) == (delivery.SAVED, delivery.DOWNLOAD)
    assert got.verdict.outcome == identity.VERIFIED
    assert out.read_bytes() == PDF
    assert marcus.asked == ["4"], "one press, of the row of that account"
    assert marcus.ctx.pages == [marcus.page]


def test_a_statement_that_is_not_listed_is_not_pressed_for(marcus):
    assert site.statement_request(marcus.page, "2025-11-01", "x1111") is None
    assert site.statement_request(marcus.page, "2026-02-01", "x2222") is None
    assert not marcus.asked


def test_the_tax_forms_tab_left_open_is_not_read_as_the_list(marcus):
    marcus.page.evaluate(
        "() => { document.getElementById('statements')"
        ".setAttribute('aria-selected', 'false'); }")
    assert not site._list_shows(marcus.page)


def _reload_with(marcus, script):
    """The page loaded again with `script` run before its own."""
    marcus.page.add_init_script(script)
    marcus.page.reload()


def test_the_year_on_show_is_waited_for_when_its_table_is_slow(marcus):
    """A table still loading draws no row and says nothing. It is not an
    empty year, and its statements are not left out."""
    _reload_with(marcus, "window.FIRST_DRAW_MS = 8000;")
    docs = site.collect_download_docs(marcus.page)
    assert [(d.date_text, d.account) for d in docs] == [
        ("2026-02-01", "x1111"), ("2026-01-01", "x1111"),
        ("2025-12-01", "x1111"), ("2025-12-01", "x2222")]


def test_a_year_on_show_that_never_draws_stops_the_list(marcus):
    _reload_with(marcus, "window.FIRST_DRAW_MS = -1;")
    with pytest.raises(site.ListStopped) as stopped:
        site.collect_download_docs(marcus.page)
    assert not stopped.value.docs
    assert site._shown_year(marcus.page) == "2026", "another year was chosen"


def test_rows_slower_than_three_seconds_after_an_empty_year_are_waited_for(marcus):
    """The notice of the empty year before stays in the panel, untouched,
    until the rows come, and it is not this year's answer."""
    site.collect_download_docs(marcus.page)            # ends on an empty year
    marcus.page.evaluate("() => { window.DELAYS = {'2025': 4500}; }")
    assert site._select_year(marcus.page, "2025")
    assert [r.date for r in site._rows(marcus.page)] == ["2025-12-01"] * 2


def test_the_statement_of_the_first_of_january_is_checked_against_december(
        marcus, tmp_path):
    """A row of 01/01/2026 holds December 2025's statement, which is in
    another year than the row, and the check says it is the one."""
    site.collect_download_docs(marcus.page)            # leaves 2023 on show
    request = site.statement_request(marcus.page, "2026-01-01", "x1111")
    assert request is not None and request.expect.is_checkable()
    rivals = (site.identity_for(SimpleNamespace(date="2026-02-01", account="x1111")),)
    out = tmp_path / "2026-01-01 Marcus Statement.pdf"
    got = delivery.deliver(marcus.page, request, out, rivals=rivals,
                           is_safe_url=site.is_safe_url, settle_ms=5000,
                           strict=False)
    assert got.outcome == delivery.SAVED
    assert got.verdict.outcome == identity.VERIFIED
    assert marcus.asked == ["2"]


def test_a_statement_of_another_period_is_not_verified(marcus, tmp_path,
                                                        monkeypatch):
    monkeypatch.setitem(PDFS, "2", PDFS["1"])          # January's, for December's row
    request = site.statement_request(marcus.page, "2026-01-01", "x1111")
    rivals = (site.identity_for(SimpleNamespace(date="2026-02-01", account="x1111")),)
    got = delivery.deliver(marcus.page, request, tmp_path / "x.pdf",
                           rivals=rivals, is_safe_url=site.is_safe_url,
                           settle_ms=5000, strict=True)
    assert got.outcome == delivery.WRONG
    assert got.verdict.outcome == identity.REFUSED


def test_something_over_the_year_picker_stops_the_run_unpressed(marcus):
    marcus.page.evaluate(
        "() => { const d = document.createElement('div');"
        " d.style.cssText = 'position:fixed;inset:0;z-index:9;"
        "background:rgba(0,0,0,0.01)';"
        " document.body.appendChild(d); }")
    with pytest.raises(pressing.Covered):
        site.collect_download_docs(marcus.page)
    assert site._shown_year(marcus.page) == "2026"
    assert marcus.page.locator("#selectStatementDate-listbox.hidden").count() == 1


def test_a_year_picker_labeled_as_something_else_is_not_pressed(marcus):
    marcus.page.evaluate(
        "() => document.getElementById('selectStatementDate')"
        ".setAttribute('title', 'Close account')")
    with pytest.raises(site.ListStopped):
        site.collect_download_docs(marcus.page)
    assert marcus.page.locator("#selectStatementDate-listbox.hidden").count() == 1


def test_a_year_labeled_as_something_else_is_not_pressed(marcus):
    marcus.page.evaluate(
        "() => [...document.querySelectorAll('#selectStatementDate-listbox li')]"
        ".find(li => li.textContent.trim() === '2025')"
        ".setAttribute('aria-label', 'Transfer money')")
    with pytest.raises(site.ListStopped):
        site.collect_download_docs(marcus.page)
    assert site._shown_year(marcus.page) == "2026"


def test_a_picker_inside_the_panel_is_not_taken_for_the_table_changing(marcus):
    """The picker drawing its own chosen year is not the table answering.
    With the picker in the panel, an empty year's notice left in place is
    still the year before's, and the rows that come late are waited for."""
    _reload_with(marcus, "window.PICKER_INSIDE = true;")
    assert site._select_year(marcus.page, "2024")
    assert site._says_empty(marcus.page)
    marcus.page.evaluate("() => { window.DELAYS = {'2025': 4500}; }")
    assert site._select_year(marcus.page, "2025")
    assert [r.date for r in site._rows(marcus.page)] == ["2025-12-01"] * 2


def _two_accounts_of_one_day(marcus, tmp_path, account):
    """The statement of `account` of 2025-12-01, checked against the other
    account's of that day, as the app hands delivery its rivals."""
    other = "x2222" if account == "x1111" else "x1111"
    request = site.statement_request(marcus.page, "2025-12-01", account)
    rivals = (site.identity_for(SimpleNamespace(date="2025-12-01", account=other)),)
    return delivery.deliver(marcus.page, request, tmp_path / "x.pdf",
                            rivals=rivals, is_safe_url=site.is_safe_url,
                            settle_ms=5000, strict=False)


@pytest.mark.parametrize("account", ["x1111", "x2222"])
def test_two_accounts_statements_of_one_day_are_each_verified(
        marcus, tmp_path, account):
    """Every account's statement is dated the 1st, so two accounts share a
    period, and the account's last digits tell them apart."""
    got = _two_accounts_of_one_day(marcus, tmp_path, account)
    assert got.verdict.outcome == identity.VERIFIED


def test_another_accounts_statement_of_the_same_day_is_refused(
        marcus, tmp_path, monkeypatch):
    monkeypatch.setitem(PDFS, "4", PDFS["3"])          # x1111's, for x2222's row
    got = _two_accounts_of_one_day(marcus, tmp_path, "x2222")
    assert got.verdict.outcome == identity.REFUSED


def test_a_statement_link_turned_off_is_left_and_the_run_goes_on(
        marcus, tmp_path, monkeypatch):
    """Nothing is pressed, nothing is asked for, and the statement is left
    for the next run rather than stop every run at it."""
    monkeypatch.setattr(pressing, "PRESS_MS", 500)
    marcus.page.evaluate(
        "() => document.querySelector(\"a[data-testid='download_1']\")"
        ".setAttribute('aria-disabled', 'true')")
    request = site.statement_request(marcus.page, "2026-02-01", "x1111")
    got = delivery.deliver(marcus.page, request, tmp_path / "x.pdf",
                           is_safe_url=site.is_safe_url, settle_ms=2000,
                           strict=False)
    assert got.outcome == delivery.NOTHING
    assert not marcus.asked
    assert not (tmp_path / "x.pdf").exists()
