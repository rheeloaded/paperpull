"""The four tabs listed and their documents saved in a real browser.

The site here is made up, on this machine, and every host name but this machine
fails to resolve, so nothing reaches Rushmore Servicing. Intercepting the
browser's requests was not enough for that. A new tab's first request can be
sent before the interception is in place. It is drawn the
way the real one was observed. Rows are blocks inside one table cell, the year
menu draws them again without asking the site for anything, and a View link
posts for a code and then opens the PDF's address in a new tab. A code works
more than once here. Whether the real one does is not known. Every value is
invented.
"""
import json
import re
import sys
import threading
import time
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import rushmoreservicing_docs as app_mod
import rushmoreservicing_site as site
from paperpull_core import pressing
from paperpull_core.testkit import StrictDelivery, text_pdf

MONTHLY, TAX, ESCROW, MISC = (t.path for t in site.TABS)


def rows(*dates, kind=""):
    return [[d, kind] for d in dates]


def listing():
    return {
        MONTHLY: {"2021": rows("Dec 3, 2021", "Nov 4, 2021"), "2020": rows("Dec 2, 2020")},
        TAX: {"2021": rows("Jan 14, 2021")},
        ESCROW: {"2021": rows("Nov 21, 2021", "May 16, 2021"), "2020": rows("Oct 9, 2020")},
        MISC: {"2021": [["Oct 22, 2021", "Insurance Related Letters"],
                        ["Mar 12, 2021", "Stand Alone Privacy Notices"]]},
    }


PAGE = r"""<!doctype html><title>Statements</title><div id="app"><main>
<nav role="navigation"><a href="/servicing/statements">Monthly</a><a href="/servicing/statements/tax">Tax (1098/1099)</a></nav>
%(extra)s<h2>%(heading)s</h2>
<label for="selected-year">Statement Period</label><select id="selected-year" name="y"></select>
<table><thead><tr><th>Date</th><th>Action</th></tr></thead><tbody><tr><td id="cell"></td></tr></tbody></table>
<h2>Got Questions?</h2><a href="/help">Year End Statement</a></main></div><script>
const data = %(data)s, menu = document.getElementById('selected-year'), cell = document.getElementById('cell');
const years = Object.keys(data).sort().reverse();
for (const y of years) menu.add(new Option(y, y));
const spoken = (date) => %(spoken)s ? '<span style="display:block;position:absolute;width:1px;height:1px;overflow:hidden">Internal ' +
  %(kind)s + ' , ' + date + ', opens PDF in new window</span>' : '';
const draw = () => { cell.innerHTML = '';
  for (const [date, kind] of data[menu.value] || []) {
    const row = document.createElement('div');
    row.innerHTML = '<div><div><div>' + date + '</div>' + (kind ? '<div>' + kind + '</div>' : '') +
      '<div><a href="#" title="View" class="v"><span aria-hidden="true"></span><span style="display:block">View</span>' + spoken(date) + '</a></div></div><hr></div>';
    row.querySelector('a').addEventListener('click', async (e) => { e.preventDefault();
      const x = new XMLHttpRequest(); x.open('POST', '/servicing/statements/get_id_hash_256');
      x.onload = () => window.open('/servicing/statements/statement?statement=' + x.responseText);
      x.send(JSON.stringify({date: date, kind: kind, tab: location.pathname})); });
    cell.appendChild(row);
  } };
menu.addEventListener('change', () => setTimeout(draw, 150)); setTimeout(draw, 100);
</script>"""
SIGN_IN = "<!doctype html><title>Sign in</title><form><input name='u'><input type='password'></form>"


class Site:
    def __init__(self):
        self.data = listing()
        self.posted, self.codes = [], {}
        self.extra = ""
        self.spoken = set(self.data)   # the tabs whose links hold words for a screen reader
        self.kind = ""                 # what those words call every document
        self.signed_out = False
        self.refuse = set()       # dates whose PDF address answers with a page
        self.prints = {}          # the statement date a row's PDF prints in place of its own

    def own_date(self, wanted):
        """A statement's PDF is dated six days before its row, and mentions
        another row's date too. The other tabs' print no statement date."""
        if wanted["tab"] not in (MONTHLY, ESCROW):
            return "A letter"
        day = date.fromisoformat(site.parse_date(wanted["date"])) - timedelta(days=6)
        return "Statement Date: %s Other date 11/04/2021" % self.prints.get(
            wanted["date"], day.strftime("%m/%d/%Y"))

    def answer(self, method, address, posted):
        """(status, content type, bytes) for one request."""
        parts = urlsplit(address)
        if method == "POST":
            code = "c%dA" % len(self.posted)
            self.codes[code] = json.loads(posted)
            self.posted.append(self.codes[code])
            return 200, "text/plain", code.encode()
        if parts.path == MONTHLY + "/statement":
            wanted = self.codes.get(parse_qs(parts.query)["statement"][0])
            if wanted is None or wanted["date"] in self.refuse:
                return 200, "text/html", b"<p>Not available</p>"
            # A headless browser turns the tab into a download and closes it.
            # Answered at once, that was over now and then (1 in 378) before
            # Playwright had heard of the tab, and nothing was there to save.
            time.sleep(0.25)
            return 200, "application/pdf", text_pdf(
                ["Invented mortgage document for a made up borrower",
                 self.own_date(wanted), "Copy of " + wanted["date"], wanted["kind"], "x" * 60])
        tab = next((t for t in site.TABS if t.path == parts.path), None)
        if self.signed_out:
            return 200, "text/html", SIGN_IN.encode()
        if tab is None:
            return 200, "text/html", b"<main><h1>My Loan</h1></main>"
        return 200, "text/html", (PAGE % {"extra": self.extra, "heading": tab.heading,
                                          "data": json.dumps(self.data[tab.path]), "spoken": json.dumps(tab.path in self.spoken),
                                          "kind": json.dumps(self.kind or tab.title or "Letter")}).encode()


@pytest.fixture(scope="module")
def browser():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        try:
            b = p.chromium.launch(args=["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"])
        except Exception as e:
            pytest.skip("no test browser here (%s)" % type(e).__name__)
        yield b
        b.close()


SITES = {}       # the made up site each server answers for, by its port


class _Handler(BaseHTTPRequestHandler):
    def _answer(self):
        size = int(self.headers.get("Content-Length") or 0)
        posted = self.rfile.read(size).decode() if size else ""
        status, ctype, data = SITES[self.server.server_address[1]].answer(self.command, self.path, posted)
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@pytest.fixture
def web(browser, monkeypatch):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    here = SITES[httpd.server_address[1]] = Site()
    here.base = "http://127.0.0.1:%d" % httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setattr(site, "BASE", here.base)
    monkeypatch.setattr(site, "is_safe_url", lambda url: (url or "").startswith(here.base + "/"))
    ctx = browser.new_context()
    here.page = ctx.new_page()
    here.page.goto(here.base + "/")
    yield here
    ctx.close()
    httpd.shutdown()
    httpd.server_close()


def config(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "document_types": ["Statement", "Escrow Statement", "Tax Document", "Other Document"], "default_start_date": "",
        "min_pdf_bytes": 100, "max_path_length": 240, "delay_min_seconds": 0,
        "delay_max_seconds": 0, "pilot_count": 5}), encoding="utf-8")
    return cfg


def run(web, tmp_path, monkeypatch, *argv):
    monkeypatch.setattr(app_mod.App, "page", lambda self: web.page)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    return app_mod.main([*argv, "--config", str(config(tmp_path))])


def saved(tmp_path):
    return sorted(p.relative_to(tmp_path / "out").as_posix() for p in (tmp_path / "out").rglob("*.pdf"))


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(site, "POLLS", 6)


def test_the_list_holds_every_tab_and_year_and_presses_nothing(web):
    docs = site.collect_documents(web.page)
    assert [(d["title"], d["date"]) for d in docs] == [
        ("Monthly Statement", "2021-12-03"), ("Monthly Statement", "2021-11-04"),
        ("Monthly Statement", "2020-12-02"), ("Tax Form 1098/1099", "2021-01-14"),
        ("Escrow Statement", "2021-11-21"), ("Escrow Statement", "2021-05-16"),
        ("Escrow Statement", "2020-10-09"),
        ("Miscellaneous - Insurance Related Letters", "2021-10-22"),
        ("Miscellaneous - Stand Alone Privacy Notices", "2021-03-12")]
    assert not web.posted and len(web.page.context.pages) == 1


def test_links_with_no_words_for_a_screen_reader_are_read_too(web):
    web.spoken = {MONTHLY}
    assert len(site.collect_documents(web.page)) == 9


def test_a_letter_about_a_payment_is_still_a_document(web, tmp_path, monkeypatch):
    """The words name the document. None of them is what the link does."""
    web.data = {**listing(), MISC: {"2021": [["Oct 22, 2021", "Payment Change Letters"]]}}
    web.kind = "Payment Change Letters"
    assert run(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert any("Payment Change Letters" in f for f in saved(tmp_path))


SPOKEN = "View Internal Monthly Statement , Dec 3, 2021, opens PDF in new window"


def test_the_words_for_a_screen_reader_come_off_only_with_the_rows_own_date():
    assert site.own_label(SPOKEN, "2021-12-03") == "View"
    assert site.own_label(SPOKEN.replace("View ", "View"), "2021-12-03") == "View"
    for label, date in ((SPOKEN, "2021-11-04"), (SPOKEN, ""),
                        (SPOKEN.replace("View", "Pay"), "2021-12-03"),
                        (SPOKEN.replace("opens PDF in new window", "pays now"), "2021-12-03"),
                        (SPOKEN + " Pay now", "2021-12-03"), ("Pay now", "2021-12-03")):
        assert not site.is_safe_control(site.own_label(label, date)), label


def test_a_scoped_run_chooses_only_its_years(web):
    docs = site.collect_documents(web.page, keep=lambda y: y == "2020")
    assert {d["date"][:4] for d in docs} == {"2020"} and len(docs) == 2


def test_everything_is_saved_once_in_its_folder_and_skipped_after(web, tmp_path, monkeypatch, capsys):
    assert run(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    files = saved(tmp_path)
    assert len(files) == 9, files
    folders = [f.split("/")[0] for f in files]
    assert (folders.count("Statements"), folders.count("Escrow Statements"),
            folders.count("Tax Documents"), folders.count("Other Documents")) == (3, 3, 1, 2)
    assert any("Insurance Related Letters" in f for f in files)
    assert len(web.posted) == 9 and len(web.page.context.pages) == 1
    assert run(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(web.posted) == 9 and saved(tmp_path) == files


def test_each_file_is_the_document_its_name_says(web, tmp_path, monkeypatch):
    from pypdf import PdfReader
    run(web, tmp_path, monkeypatch, "--all", "--yes")
    records = json.loads((tmp_path / "out" / "progress.json").read_text(encoding="utf-8"))
    for rec in records.values():
        text = PdfReader(rec["pdf_path"]).pages[0].extract_text()
        printed = re.search(r"[A-Z][a-z]{2} \d{1,2}, 20\d\d", text)[0]
        assert site.parse_date(printed) == rec["date"]


def test_a_tab_whose_answer_cannot_be_read_is_asked_for_again(web, tmp_path, monkeypatch):
    """A browser that shows a PDF itself may not hand its bytes over."""
    from paperpull_core import intake
    monkeypatch.setattr(intake, "body", lambda *a, **k: None)
    assert run(web, tmp_path, monkeypatch, "--pilot", "--max-docs", "2") == 0
    assert len(saved(tmp_path)) == 2 and len(web.posted) == 2


def test_a_pilot_stops_at_its_count(web, tmp_path, monkeypatch):
    assert run(web, tmp_path, monkeypatch, "--pilot", "--max-docs", "2") == 0
    assert len(saved(tmp_path)) == 2 and len(web.posted) == 2


def test_a_dry_run_presses_nothing(web, tmp_path, monkeypatch):
    run(web, tmp_path, monkeypatch, "--all", "--yes", "--dry-run")
    assert not web.posted and not saved(tmp_path)


def test_two_letters_of_one_day_and_type_are_both_saved(web, tmp_path, monkeypatch):
    web.data = {**listing(), MISC: {"2021": [["Oct 22, 2021", "Letters"], ["Oct 22, 2021", "Letters"]]}}
    assert run(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(saved(tmp_path)) == 9
    run(web, tmp_path, monkeypatch, "--all", "--yes")
    assert len(web.posted) == 9


def test_a_third_alike_beside_two_saved_is_never_guessed(web, tmp_path, monkeypatch, capsys):
    two = [["Oct 22, 2021", "Letters"]] * 2
    web.data = {**listing(), MISC: {"2021": two}}
    run(web, tmp_path, monkeypatch, "--all", "--yes")
    web.data = {**listing(), MISC: {"2021": two + two[:1]}}
    run(web, tmp_path, monkeypatch, "--all", "--yes")
    assert len(web.posted) == 9
    assert "does not say which is which" in capsys.readouterr().out


def test_one_document_that_will_not_come_fails_alone_and_is_tried_again(web, tmp_path, monkeypatch):
    real = app_mod.delivery.deliver
    monkeypatch.setattr(app_mod.delivery, "deliver",
                        lambda *a, **k: real(*a, **{**k, "settle_ms": 1500}))
    web.refuse = {"Nov 4, 2021"}
    assert run(web, tmp_path, monkeypatch, "--all", "--yes") == 1
    assert len(saved(tmp_path)) == 8 and len(web.page.context.pages) == 1
    web.refuse = set()
    assert run(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(saved(tmp_path)) == 9


def test_a_sign_out_while_a_document_is_sought_stops_the_run(web, tmp_path, monkeypatch):
    real = app_mod.delivery.deliver

    def then_out(*a, **k):
        web.signed_out = True
        web.refuse = {"Dec 3, 2021"}
        return real(*a, **{**k, "settle_ms": 1500})
    monkeypatch.setattr(app_mod.delivery, "deliver", then_out)
    with pytest.raises(SystemExit):
        run(web, tmp_path, monkeypatch, "--all", "--yes")
    assert len(web.posted) == 1 and not saved(tmp_path)


def test_a_statement_dated_for_another_row_goes_to_review(web, tmp_path, monkeypatch):
    web.prints = {"Dec 3, 2021": "10/29/2021"}
    assert run(web, tmp_path, monkeypatch, "--all", "--yes") == 1
    assert len([f for f in saved(tmp_path) if f.startswith("Manual Review/")]) == 1
    assert len(saved(tmp_path)) == 9


@pytest.mark.parametrize("change", [
    {TAX: {}},                                              # a tab with no year
    {TAX: {"2021": []}},                                    # a year with nothing
    {TAX: {"2021": rows("Jan 14, 2020")}},                   # a row of another year
    {TAX: {"All": rows("Jan 14, 2021")}},                    # a menu of something else
    {MISC: {"2021": rows("Oct 22, 2021")}},                 # a letter with no type
    {MONTHLY: {"2021": rows("Dec 3, 2021"), "2020": []}},   # a second year that stays empty
])
def test_a_list_it_cannot_read_whole_stops(change, web, quick):
    web.data = {**listing(), **change}
    with pytest.raises(site.ListNotRead):
        site.collect_documents(web.page)
    assert not web.posted


def test_a_stopped_list_is_not_noted_whole(web, tmp_path, monkeypatch, quick):
    web.data = {**listing(), TAX: {}}
    with pytest.raises(SystemExit):
        run(web, tmp_path, monkeypatch, "--all", "--yes")
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is False and not saved(tmp_path)


def test_a_second_loan_stops_the_list(web):
    web.extra = "<h3>My Loans</h3>"
    with pytest.raises(site.SeveralLoans):
        site.collect_documents(web.page)


@pytest.mark.parametrize("add", [
    "<div>Dec 1, 2021</div>",                               # a date with no document
    "<div>Dec 1, 2021 <a href='#'>Pay now</a></div>",       # a link of another kind
    "<div>Dec 1, 2021 <a href='/servicing/payments'>View</a></div>",   # one that leads elsewhere
])
def test_a_row_of_another_kind_stops_the_list(add, web):
    web.page.goto(web.base + MONTHLY)
    web.page.wait_for_selector("main table a")
    web.page.evaluate("h => document.getElementById('cell').insertAdjacentHTML('beforeend', h)", add)
    got = site._read(web.page)
    with pytest.raises(site.ListNotRead):
        site._checked_rows(got, site.TABS[0])


@pytest.mark.parametrize("change,why", [
    ({"dates": []}, "one date"), ({"dates": ["Dec 3, 2021", "Dec 9, 2021"]}, "one date"),
    ({"links": 2}, "more than one control"), ({"label": "Pay now"}, "its own date"),
    ({"here": False}, "another page")])
def test_a_refused_row_says_which_part_was_wrong(change, why):
    row = {"label": "View", "dates": ["Dec 3, 2021"], "links": 1, "here": True, "others": [], **change}
    with pytest.raises(site.ListNotRead) as stop:
        site._checked_rows({"tables": 1, "dates": 1, "rows": [row]}, site.TABS[0])
    assert why in str(stop.value) and "Pay" not in str(stop.value)


def test_a_row_that_changed_before_the_press_is_not_pressed(web):
    site.collect_documents(web.page)
    request = site.document_request(web.page, "Monthly Statement", "2021-12-03")
    web.page.evaluate("document.querySelector('#cell > div').remove()")
    with pytest.raises(RuntimeError):
        request.trigger()
    assert not web.posted


def test_something_over_the_link_stops_the_run_and_nothing_is_pressed(web):
    request = site.document_request(web.page, "Monthly Statement", "2021-12-03")
    web.page.evaluate("document.body.insertAdjacentHTML('beforeend', '<div "
                      "style=\"position:fixed;inset:0;z-index:9;background:#fff\">Chat</div>')")
    with pytest.raises(pressing.Stop):
        request.trigger()
    assert not web.posted


def test_a_document_no_longer_listed_is_not_pressed(web):
    assert site.document_request(web.page, "Monthly Statement", "2021-12-09") is None
    assert site.document_request(web.page, "Some Other Paper", "2021-12-03") is None
    assert not web.posted


def test_each_capture_closes_the_tab_it_opened(web, tmp_path, monkeypatch):
    spy = StrictDelivery().install(monkeypatch)
    run(web, tmp_path, monkeypatch, "--all", "--yes", "--type", "Statement")
    assert len(spy.calls) == 3 and not web.posted
    assert all(c.arguments["request"].close_new_tabs for c in spy.calls)


ROWS = ["2031-02-11", "2031-02-19", "2031-03-14", "2031-04-09"]


@pytest.mark.parametrize("printed,row", [
    ("2031-02-15", "2031-02-19"), ("2031-02-19", "2031-02-19"), ("2031-03-12", "2031-03-14"),
    ("2031-02-01", "2031-02-11"), ("2031-04-10", None)])
def test_a_statement_is_under_the_first_row_on_or_after_its_date(printed, row):
    assert site.listed_date(printed, ROWS) == row


@pytest.mark.parametrize("text,iso", [
    ("Statement Date: 02/15/2031 Payment Due Date: 03/01/2031", "2031-02-15"),
    ("STATEMENT  DATE\n2/7/2031", "2031-02-07"), ("Statement Date February 15, 2031", "2031-02-15"),
    ("Payment Due Date: 03/01/2031", None), ("Statement Date: 15/02/2031", None),
    ("Statement Date: see below 02/15/2031", None), ("", None)])
def test_only_the_labelled_statement_date_is_read(text, iso):
    assert site.statement_date(text) == iso


def test_a_sign_in_page_lists_nothing(web):
    web.signed_out = True
    web.page.goto(web.base + MONTHLY)
    with pytest.raises(site.ListNotRead):
        site.collect_documents(web.page)
    assert not site.has_statement_list(web.page)


@pytest.mark.parametrize("text,iso", [("Dec 3, 2021", "2021-12-03"), ("September 9, 2021", "2021-09-09"),
                                      ("12/03/2021", None), ("Dec 48, 2021", None), ("Foo 8, 2021", None), ("", None)])
def test_a_date_is_read_only_in_the_form_the_tabs_show(text, iso):
    assert site.parse_date(text) == iso


@pytest.mark.parametrize("label", ["Pay now", "View payment", "View and pay", "Make a payment", "Request payoff",
                                   "Go paperless", "Edit profile", "Get Help", "View all", ""])
def test_only_a_bare_view_may_be_pressed(label):
    assert site.is_safe_control("View")
    assert not site.is_safe_control(label)
