"""The bank's statements and the mortgage site's four tabs listed and saved in a real browser.

The site here is made up, on this machine, and every host name but this machine
fails to resolve, so nothing reaches TD Bank. Intercepting the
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
import tdbank_docs as app_mod
import tdbank_site as site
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
const spoken = (date, kind) => %(spoken)s ? '<span style="display:block;position:absolute;width:1px;height:1px;overflow:hidden">Internal ' +
  (kind || %(kind)s) + ' , ' + date + ', opens PDF in new window</span>' : '';
const draw = () => { cell.innerHTML = '';
  for (const [date, kind] of data[menu.value] || []) {
    const row = document.createElement('div');
    row.innerHTML = '<div><div><div>' + date + '</div>' + (kind && %(typed)s ? '<div>' + kind + '</div>' : '') +
      '<div><a href="#" title="View" class="v"><span aria-hidden="true"></span><span style="display:block">View</span>' + spoken(date, kind) + '</a></div></div><hr></div>';
    row.querySelector('a').addEventListener('click', async (e) => { e.preventDefault();
      const x = new XMLHttpRequest(); x.open('POST', '/servicing/statements/get_id_hash_256');
      x.onload = () => window.open('/servicing/statements/statement?statement=' + x.responseText);
      x.send(JSON.stringify({date: date, kind: kind, tab: location.pathname})); });
    cell.appendChild(row);
  } };
menu.addEventListener('change', () => setTimeout(draw, 150)); setTimeout(draw, 100);
</script>"""
# A tab with no documents, as TD Bank draws it, with invented words around the
# ones that are looked for.
EMPTY = """<!doctype html><title>Statements</title><main><h1>Statements</h1><h2>%s</h2><hr>
<p>Starting 01/02, your new statements will be available here, but you may need to call 555-010-0100 for others.</p>
<h2>Got Questions?</h2><a href="/help">Year End Statement</a></main>"""
# The bank draws one page again and again, with its place after the # in the address.
BANK = r"""<!doctype html><title>Accounts</title><div role="main" id="m"></div>
<div role="dialog" style="display:none"><h1>Leaving</h1><button onclick="pressed('back')">Go back</button>
<button onclick="pressed('go'); leave()">Continue to site</button></div><script>
window.did = window.did || []; const pressed = (w) => window.did.push(w);
const has = %(site)s, m = document.getElementById('m');
const leave = () => window.open('/servicing/overview');
const row = (i) => { const name = has.accounts[i][0]; pressed(name);
  if (name !== 'MORTGAGE') { location.hash = '#/accounts/id' + i + '/activity'; return; }
  if (has.asks) document.querySelector('[role=dialog]').style.display = 'block'; else if (has.opens) leave(); };
const view = async (i, date) => { pressed('View ' + date); load();
  const got = await fetch('/bank/api/v1/documents/statement/image/pdf', {method: 'POST', body: JSON.stringify({account: has.accounts[i][1], date: date})});
  const a = document.createElement('a'); a.href = URL.createObjectURL(await got.blob()); a.download = 'View PDF Statement_.pdf';
  document.body.appendChild(a); a.click(); };
const statements = (i) => {
  m.innerHTML = '<ngp-account-overview-dropdown><select>' + has.accounts.map((a, j) =>
    '<option' + (j === i ? ' selected' : '') + '>' + a[0] + ' (' + a[1] + ')</option>').join('') + '</select></ngp-account-overview-dropdown>' +
    '<ngp-account-document><ngp-account-document-toolbar><label>Select year: <select id="y"></select></label>' +
    '<label>Show: <select><option>Statements</option><option>Notices</option></select></label><div role="button" onclick="pressed(\'help\')">Help</div>' +
    '</ngp-account-document-toolbar><table role="grid"><tbody id="t"></tbody></table></ngp-account-document><button onclick="pressed(\'paperless\')">Go paperless for all</button>';
  const y = document.getElementById('y'), t = document.getElementById('t');
  for (const year of has.years) y.add(new Option(year, year));
  const draw = async () => { const year = y.value;
    const got = await (await fetch('/bank/api/v1/documents/statement?accountId=id' + i + '&stmtYear=' + year)).json();
    setTimeout(() => { t.innerHTML = '<tr><th>Date</th><th>Document Type</th><th>Details</th></tr>' + got.drawn.map(([date, kind]) =>
      '<tr><td><div>' + date + '</div></td><td><div>' + kind + '</div></td><td><a role="button" aria-label="View" style="display:inline-block;width:20px;height:20px" ' +
      'onclick="view(' + i + ', \'' + date + '\')"><span style="display:none">View</span><span></span></a></td></tr>').join(''); }, 120); };
  y.addEventListener('change', draw); draw(); };
const show = () => { const at = location.hash.split('/');
  if (at[1] === 'accounts' && at[3] === 'statements') return statements(+at[2].slice(2));
  if (at[1] === 'accounts' && at[3] === 'activity') { m.innerHTML = '<div role="tablist"><div role="tab">Activity</div><div role="tab" ' +
    'onclick="pressed(\'tab\'); location.hash = \'#/accounts/' + at[2] + '/statements\'"><div>Statements &amp; Notices</div></div></div><div role="button" onclick="pressed(\'order\')">Order checks</div>'; return; }
  m.innerHTML = '<ngp-accounts-table><table><tbody>' + has.accounts.map((a, i) => '<tr onclick="row(' + i + ')"><td><span aria-label="' + a[0] + '">' + a[0] +
    '<span></span></span><br><span aria-label="' + a[1] + '">' + a[1] + '</span></td><td>$1.00</td></tr>').join('') +
    '<tr><td aria-label="Total">Total</td><td>$1.00</td></tr></tbody></table></ngp-accounts-table><button id="pay" onclick="pressed(\'pay\')">Quick transfer</button>'; };
// Its loading screen, over the whole window for a while after every change.
const load = () => { if (!has.loads) return; const over = document.createElement('div'); over.textContent = 'Loading';
  over.style.cssText = 'position:fixed;inset:0;background:#fff8;z-index:99'; over.onclick = () => pressed('loading');
  document.body.appendChild(over); if (has.loads > 0) setTimeout(() => over.remove(), has.loads); };
addEventListener('hashchange', () => { show(); load(); }); show(); load();
</script>"""
SIGN_IN = "<!doctype html><title>Sign in</title><form><input name='u'><input type='password'></form>"


class Site:
    def __init__(self):
        self.data = listing()
        self.posted, self.codes = [], {}
        self.extra = ""
        self.accounts = [["TD SAMPLE CHECKING", "x0001"], ["MORTGAGE", "x0002"]]
        self.years = ["2021", "2020", "2019"]
        # Statements by the account's digits and year, as [date, type].
        self.statements = {"x0001": {
            "2021": [["December 9, 2021", "Statement - December"], ["November 9, 2021", "Statement - November"]],
            "2020": [["December 9, 2020", "Statement - December"]], "2019": []}}
        self.short = 0             # rows the bank counts and does not draw
        self.viewed, self.ends = [], {}     # what View asked for, and the last day a PDF prints
        self.bank_out = False
        self.loads = 0             # how long the bank's loading screen stays, in ms, -1 for good
        self.asks, self.opens = False, True      # whether the bank asks first, and opens it at all
        self.empty = set()             # the tabs that say they have no documents yet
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
        if parts.path.endswith("/documents/statement/image/pdf"):
            wanted = json.loads(posted)
            self.viewed.append((wanted["account"], wanted["date"]))
            day = date.fromisoformat(site.parse_date(wanted["date"]))
            return 200, "application/pdf", text_pdf(
                ["Invented bank statement for a made up customer", "Account " + wanted["account"],
                 "Statement Period: %s-%s" % ((day - timedelta(days=29)).strftime("%b %d %Y"),
                                              self.ends.get(wanted["date"], day.strftime("%b %d %Y"))), "x" * 60])
        if parts.path.endswith("/documents/statement"):
            query = parse_qs(parts.query)
            number = self.accounts[int(query["accountId"][0][2:])][1]
            drawn = self.statements.get(number, {}).get(query["stmtYear"][0], [])
            return 200, "application/json", json.dumps({
                "statementIds": [{"statementDate": "", "key": ""}] * (len(drawn) + self.short), "drawn": drawn}).encode()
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
        if parts.path == "/bank":
            if self.bank_out:
                return 200, "text/html", b"<h1>Thanks for using Online Banking!</h1><a role='button'>Log In</a>"
            return 200, "text/html", (BANK % {"site": json.dumps({
                "accounts": self.accounts, "years": self.years, "asks": self.asks, "opens": self.opens, "loads": self.loads})}).encode()
        if tab is None:
            return 200, "text/html", b"<main><h1>My Loan</h1></main>"
        if tab.path in self.empty:
            return 200, "text/html", (EMPTY % tab.heading).encode()
        return 200, "text/html", (PAGE % {"extra": self.extra, "heading": tab.heading,
                                          "data": json.dumps(self.data[tab.path]), "spoken": json.dumps(tab.path in self.spoken),
                                          "typed": json.dumps(tab.path == MISC),
                                          "kind": json.dumps(self.kind or ("Monthly Statement" if tab.path == MONTHLY else tab.title) or "Letter")}).encode()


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
    monkeypatch.setattr(site, "MORTGAGE_BASE", here.base)
    monkeypatch.setattr(site, "ACCOUNTS_URL", here.base + "/bank#/accounts")
    # The bank is drawn under /bank here, and everything else is the mortgage site.
    monkeypatch.setattr(site, "is_safe_url", lambda url: (url or "").replace("blob:", "", 1).startswith(here.base + "/"))
    monkeypatch.setattr(site, "on_bank", lambda url: (url or "").startswith(here.base + "/bank"))
    monkeypatch.setattr(site, "on_mortgage", lambda url: site.is_safe_url(url) and not site.on_bank(url))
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
    """A run on the mortgage site alone, with the bank's own part left out."""
    monkeypatch.setattr(app_mod.App, "_list_bank", lambda self, unread: ([], 1))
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
        ("Mortgage Statement", "2021-12-03"), ("Mortgage Statement", "2021-11-04"),
        ("Mortgage Statement", "2020-12-02"), ("Mortgage Tax Form 1098/1099", "2021-01-14"),
        ("Mortgage Escrow Statement", "2021-11-21"), ("Mortgage Escrow Statement", "2021-05-16"),
        ("Mortgage Escrow Statement", "2020-10-09"),
        ("Mortgage Letter - Insurance Related Letters", "2021-10-22"),
        ("Mortgage Letter - Stand Alone Privacy Notices", "2021-03-12")]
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


def test_tabs_that_say_they_are_empty_leave_the_list_whole(web, tmp_path, monkeypatch, capsys):
    web.empty = {TAX, ESCROW}
    assert run(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert "may not be whole" not in capsys.readouterr().out
    assert len(saved(tmp_path)) == 5 and noted_whole(tmp_path) is True


def test_a_heading_is_known_whatever_its_capitals(web, monkeypatch):
    monkeypatch.setattr(site, "TABS", tuple(t._replace(heading=t.heading.upper()) for t in site.TABS))
    got = {"lines": ["Monthly Statements"], "rows": [{"dates": ["Dec 3, 2021"]}], "year": "2021"}
    assert site._showing(got, site.TABS[0])


def test_the_empty_sentence_beside_a_table_or_a_menu_is_no_empty_tab():
    said = {"lines": ["Escrow statements", "Starting 01/02, your new statements will be available here"]}
    assert site._says_empty(said, site.TABS[2])
    for more in ({"tables": 1}, {"menus": 1}, {"dates": 1}, {"rows": [{}]}, {"lines": ["Escrow statements"]}):
        assert not site._says_empty({**said, **more}, site.TABS[2])


def test_a_letter_on_the_monthly_tab_is_filed_as_a_letter(web, tmp_path, monkeypatch, capsys):
    """Its row shows only a date. The words for a screen reader name it."""
    web.data = {**listing(), MONTHLY: {"2021": [["Dec 3, 2021", ""], ["Nov 4, 2021", "Made Up Letter"], ["Nov 4, 2021", ""]]}}
    docs = [d for d in site.collect_documents(web.page) if d["date"] >= "2021-11-04"]
    assert [d["title"] for d in docs[:3]] == ["Mortgage Statement", "Mortgage Monthly Tab - Made Up Letter", "Mortgage Statement"]
    assert run(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert "Other Documents/2021-11-04 TD Bank Made Up Letter.pdf" in saved(tmp_path)
    posted = [w["kind"] for w in web.posted if w["tab"] == MONTHLY]
    assert sorted(posted) == ["", "", "Made Up Letter"]


def noted_whole(tmp_path):
    return json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))["complete"]


@pytest.mark.parametrize("change,said", [
    ({TAX: {}}, "The Tax tab shows no documents."),
    ({TAX: {"2021": []}}, "The Tax tab shows no documents for 2021."),
    ({TAX: {"2021": [], "2020": rows("Jan 14, 2020")}}, "The Tax tab shows no documents for 2021."),
    ({MONTHLY: {"2021": rows("Dec 3, 2021", "Nov 4, 2021", "Oct 5, 2021"), "2020": []}},
     "The Monthly tab shows no documents for 2020."),
])
def test_an_empty_tab_does_not_hold_up_the_others_and_is_never_called_whole(
        change, said, web, tmp_path, monkeypatch, quick, capsys):
    web.data = {**listing(), **change}
    listed = sum(len(r) for tab in web.data.values() for r in tab.values())
    with pytest.raises(SystemExit):
        run(web, tmp_path, monkeypatch, "--all", "--yes")
    assert said in capsys.readouterr().out
    assert len(saved(tmp_path)) == listed and noted_whole(tmp_path) is False


def test_a_whole_list_is_noted_whole(web, tmp_path, monkeypatch):
    run(web, tmp_path, monkeypatch, "--discover")
    assert noted_whole(tmp_path) is True


def test_nothing_on_any_tab_stops_the_list(web, quick):
    web.data = {t: {} for t in web.data}
    with pytest.raises(site.ListNotRead):
        site.collect_documents(web.page, unread=[])


def test_a_stopped_list_is_not_noted_whole(web, tmp_path, monkeypatch, quick):
    web.data = {**listing(), TAX: {"2021": rows("Jan 14, 2020")}}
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
    with pytest.raises(site.ListNotRead):
        site._checked_rows({"tables": 1, "dates": 1, "rows": [row]}, site.TABS[0])
    assert why in site.last_stop() and "Pay" not in site.last_stop()


def test_a_row_that_changed_before_the_press_is_not_pressed(web):
    site.collect_documents(web.page)
    request = site.document_request(web.page, "Mortgage Statement", "2021-12-03")
    web.page.evaluate("document.querySelector('#cell > div').remove()")
    with pytest.raises(RuntimeError):
        request.trigger()
    assert not web.posted


def test_something_over_the_link_stops_the_run_and_nothing_is_pressed(web):
    request = site.document_request(web.page, "Mortgage Statement", "2021-12-03")
    web.page.evaluate("document.body.insertAdjacentHTML('beforeend', '<div "
                      "style=\"position:fixed;inset:0;z-index:9;background:#fff\">Chat</div>')")
    with pytest.raises(pressing.Stop):
        request.trigger()
    assert not web.posted


def test_a_document_no_longer_listed_is_not_pressed(web):
    assert site.document_request(web.page, "Mortgage Statement", "2021-12-09") is None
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


def _pressed(web, page=None):
    return (page or web.page).evaluate("window.did")


def attached(web, tmp_path, monkeypatch, *argv, start="/bank"):
    """A run attached to the person's window, whose one tab is at `start`."""
    web.page.goto(web.base + start)
    real = app_mod.App.__init__

    def init(self, args):
        real(self, args)
        self._cdp_mode = True
    monkeypatch.setattr(app_mod.App, "__init__", init)
    monkeypatch.setattr(app_mod.App, "browser", lambda self: web.page.context)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    code = app_mod.main([*argv, "--config", str(config(tmp_path))])
    monkeypatch.setattr(app_mod.App, "__init__", real)
    return code


@pytest.mark.parametrize("asks,pressed", [(False, ["MORTGAGE"]), (True, ["MORTGAGE", "go"])])
def test_the_mortgage_is_opened_from_the_banks_accounts_page(asks, pressed, web):
    web.asks = asks
    web.page.goto(web.base + "/bank")
    opened, why = site.open_mortgage(web.page)
    assert why == "" and opened.url == web.base + "/servicing/overview"
    assert _pressed(web) == pressed and len(web.page.context.pages) == 2


@pytest.mark.parametrize("names", [["TD SAMPLE CHECKING"], ["MORTGAGE PAYMENT"], ["PAY MORTGAGE"]])
def test_nothing_is_pressed_without_the_one_mortgage_row(names, web):
    web.accounts = [[n, "x000%d" % i] for i, n in enumerate(names)]
    web.page.goto(web.base + "/bank")
    assert "lists no mortgage" in site.open_mortgage(web.page)[1]
    assert _pressed(web) == []


def test_two_mortgages_stop_before_any_press(web):
    web.accounts = [["MORTGAGE", "x0001"], ["MORTGAGE", "x0002"]]
    web.page.goto(web.base + "/bank")
    assert "more than one mortgage" in site.open_mortgage(web.page)[1]
    assert _pressed(web) == []


def test_a_mortgage_that_does_not_open_is_pressed_once(web, monkeypatch):
    monkeypatch.setattr(site, "OPEN_POLLS", 6)
    web.opens = False
    web.page.goto(web.base + "/bank")
    assert site.open_mortgage(web.page) == (None, "the mortgage site did not open")
    assert _pressed(web) == ["MORTGAGE"]


def _bank_docs(web, keep=None):
    web.page.goto(web.base + "/bank")
    accounts, mortgages, others = site.bank_accounts(web.page)
    return site.collect_bank(web.page, accounts, keep=keep)


def test_the_bank_statements_of_every_year_are_listed(web):
    docs = _bank_docs(web)
    assert [(d["title"], d["date"], d["account"]) for d in docs] == [
        ("Checking Statement", "2021-12-09", "x0001"), ("Checking Statement", "2021-11-09", "x0001"),
        ("Checking Statement", "2020-12-09", "x0001")]
    assert _pressed(web) == ["TD SAMPLE CHECKING", "tab"] and not web.viewed


def test_every_checking_and_savings_account_is_listed(web):
    web.accounts = [["TD SAMPLE CHECKING", "x0001"], ["TD SAMPLE SAVINGS", "x0003"], ["HOME EQUITY", "x0004"], ["MORTGAGE", "x0002"]]
    web.statements["x0003"] = {"2021": [["December 9, 2021", "Statement - December"]]}
    web.page.goto(web.base + "/bank")
    assert site.bank_accounts(web.page)[1:] == (1, 1)
    docs = _bank_docs(web)
    assert [(d["title"], d["account"]) for d in docs][-1] == ("Savings Statement", "x0003") and len(docs) == 4


def test_a_scoped_run_reads_only_its_years_of_the_bank(web):
    assert {d["date"][:4] for d in _bank_docs(web, keep=lambda y: y == "2020")} == {"2020"}


@pytest.mark.parametrize("change", ["a row missing", "another type", "a date of another year"])
def test_a_year_that_does_not_read_whole_stops_the_bank_list(change, web, quick):
    if change == "a row missing":
        web.short = 1
    elif change == "another type":
        web.statements["x0001"]["2021"][0][1] = "Tax Form"
    else:
        web.statements["x0001"]["2021"][0][0] = "December 9, 2018"
    with pytest.raises(site.ListNotRead):
        _bank_docs(web)
    assert not web.viewed


def test_a_year_with_no_rows_and_no_count_is_never_taken_for_empty(web, quick, monkeypatch):
    monkeypatch.setattr(site.Answers, "count", lambda self, year: None)
    with pytest.raises(site.ListNotRead):
        _bank_docs(web)


def test_a_full_run_saves_the_bank_first_and_then_the_mortgage(web, tmp_path, monkeypatch, capsys):
    assert attached(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    files = saved(tmp_path)
    assert len(files) == 12 and noted_whole(tmp_path) is True, capsys.readouterr().out
    assert "Statements/2021-12-09 TD Bank Checking Statement.pdf" in files
    assert [v[1] for v in web.viewed] == ["December 9, 2021", "November 9, 2021", "December 9, 2020"]
    # Nothing else of the bank's was ever pressed.
    assert set(_pressed(web)) <= {"TD SAMPLE CHECKING", "tab", "MORTGAGE", "go"} | {"View " + v[1] for v in web.viewed}
    records = json.loads((tmp_path / "out" / "progress.json").read_text(encoding="utf-8"))
    from pypdf import PdfReader
    for rec in records.values():
        if rec["title"] == "Checking Statement":
            text = PdfReader(rec["pdf_path"]).pages[0].extract_text()
            assert site.period_end(text) == rec["date"] and rec["account"] in text
    capsys.readouterr()
    assert attached(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert saved(tmp_path) == files and len(web.viewed) == 3 and len(web.posted) == 9


def test_the_banks_loading_screen_is_waited_for(web, tmp_path, monkeypatch):
    """It lies over the page longer than the core waits by itself."""
    web.loads = 4000
    assert attached(web, tmp_path, monkeypatch, "--pilot", "--max-docs", "3") == 0
    assert len(saved(tmp_path)) == 3 and "loading" not in _pressed(web)


def test_a_loading_screen_that_stays_stops_the_run_with_nothing_pressed(web, monkeypatch):
    monkeypatch.setattr(site, "LOADING_MS", 800)
    web.loads = -1
    with pytest.raises(pressing.Covered):
        _bank_docs(web)
    assert _pressed(web) == []


def test_a_sign_in_with_no_mortgage_saves_the_bank_alone(web, tmp_path, monkeypatch, capsys):
    web.accounts = web.accounts[:1]
    assert attached(web, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert "lists no mortgage" in capsys.readouterr().out
    assert len(saved(tmp_path)) == 3 and noted_whole(tmp_path) is True


def test_with_only_the_mortgage_tab_open_its_documents_are_saved_and_the_rest_is_named(web, tmp_path, monkeypatch, capsys, quick):
    with pytest.raises(SystemExit):
        attached(web, tmp_path, monkeypatch, "--all", "--yes", start="/servicing/overview")
    assert "The checking and savings accounts were not read" in capsys.readouterr().out
    assert len(saved(tmp_path)) == 9 and noted_whole(tmp_path) is False


def test_a_mortgage_tab_signed_out_meanwhile_is_opened_again(web, tmp_path, monkeypatch):
    """The bank's documents can take longer than the mortgage site waits."""
    dead = web.page.context.new_page()
    dead.goto(web.base + "/servicing/signin")
    web.accounts = web.accounts[1:]
    assert attached(web, tmp_path, monkeypatch, "--pilot", "--max-docs", "1") == 0
    assert len(saved(tmp_path)) == 1


def test_a_bank_that_signed_out_lists_nothing_of_it(web, tmp_path, monkeypatch, capsys, quick):
    web.bank_out = True
    with pytest.raises(SystemExit):
        attached(web, tmp_path, monkeypatch, "--discover")
    out = capsys.readouterr().out
    assert "accounts page did not show" in out and "click your mortgage" in out
    assert not web.viewed and not web.posted


def test_a_statement_that_prints_another_ones_period_goes_to_review(web, tmp_path, monkeypatch, capsys):
    web.accounts = web.accounts[:1]
    web.ends = {"December 9, 2021": "Nov 09 2021"}
    attached(web, tmp_path, monkeypatch, "--all", "--yes")
    assert "Manual Review/2021-12-09 TD Bank Checking Statement.pdf" in saved(tmp_path)
    # A date that is no listed statement's says nothing.
    assert "Statements/2021-11-09 TD Bank Checking Statement.pdf" in saved(tmp_path)


def test_a_bank_statement_is_pressed_only_on_its_own_accounts_page(web):
    web.page.goto(web.base + "/bank")
    accounts = site.bank_accounts(web.page)[0]
    site.open_statements(web.page, accounts[0])
    assert site.bank_request(web.page, "Checking Statement", "2020-12-09", "x0001") is not None
    assert site.bank_request(web.page, "Checking Statement", "2020-12-08", "x0001") is None
    with pytest.raises(pressing.Stop):
        site.bank_request(web.page, "Checking Statement", "2020-12-09", "x0009")
    assert not web.viewed


def test_the_period_a_statement_prints():
    assert site.period_end("Statement Period: Nov 10 2021-Dec 09 2021") == "2021-12-09"
    assert site.period_end("Statement Period: Nov 10, 2021 - Dec 9, 2021 Cust Ref") == "2021-12-09"
    assert site.period_end("Period ending soon") is None


@pytest.mark.parametrize("label", ["Go back", "Continue", "Continue to payment", "Continue to pay now", "Continue to transfer"])
def test_only_the_continue_button_seen_is_pressed(label):
    assert site._CONTINUE_RE.match("Continue to site") and not site._CONTINUE_RE.match(label)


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
