"""Santander Bank's Statements & Documents table, in a real offline Chromium,
with invented statements and PDFs, and the facts that must not drift once an
archive exists.

The page is served at https://rolb.santanderbank.com/OnlineBanking/ by a
route, so nothing leaves the machine. Each PDF carries its statement ID in
its metadata, so a test can say which row's document was saved."""
import base64
import io
import json
import os
import re
import sys
from pathlib import Path

import pytest
from playwright.sync_api import Error, sync_playwright
from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: E402  binds this provider's AppSpec
import santanderus_docs as docs  # noqa: E402
import santanderus_site as site  # noqa: E402
from paperpull_core.urls import sign_in_address  # noqa: E402
from paperpull_core import api_census, pressing  # noqa: E402
from paperpull_core.run_reporting import ListNotRead  # noqa: E402

APP = Path(__file__).resolve().parents[1]
PORT = "9343"
HOME = "https://rolb.santanderbank.com/OnlineBanking/#"

ROWS = [("E-Statement", "900000003", "Nov 30, 2026"),
        ("E-Statement", "900000002", "Oct 31, 2026"),
        ("E-Statement", "900000001", "Sep 30, 2026")]


def pdf_of(marker):
    out = io.BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_metadata({"/Subject": f"statement {marker}", "/Keywords": "x" * 3000})
    writer.write(out)
    return out.getvalue()


def page_html(rows=ROWS, extra="", heads=("STATUS", "STATEMENT ID", "STATEMENT DATE")):
    body = "".join(
        f'<tr><td>{s}</td><td><a href="#" data-id="{i}">{i}</a></td><td>{d}</td></tr>'
        for s, i, d in rows)
    pdfs = {i: base64.b64encode(pdf_of(i)).decode() for _, i, _ in rows}
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Online Banking</title></head><body>
<nav><a href="#">Transfers</a><a href="#">Pay bills</a><a href="#">Statements &amp; Documents</a></nav>
<main><table id="st"><thead><tr>{"".join(f"<th>{h}</th>" for h in heads)}</tr></thead>
<tbody>{body}</tbody></table>{extra}</main>
<script>
window.PDFS = {json.dumps(pdfs)}; window.clicks = JSON.parse(sessionStorage.clicks || "[]");
document.addEventListener('click', e => {{
  const a = e.target.closest('a,button'); if (!a) return;
  e.preventDefault(); window.clicks.push(a.dataset.id || a.textContent); sessionStorage.clicks = JSON.stringify(window.clicks);
  const id = a.dataset.id; if (!id) return;
  if (window.deliver) return window.deliver(id);
  const bytes = Uint8Array.from(atob(window.PDFS[id]), c => c.charCodeAt(0));
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([bytes], {{type: 'application/pdf'}}));
  link.download = 'statement.pdf'; window.save(link);
}});
window.save = link => {{ const f = document.createElement('iframe'); f.hidden = true;
  document.body.append(f); HTMLAnchorElement.prototype.click.call(link); }};
</script></body></html>""".replace("document.addEventListener('click', e => {",
                                   "document.addEventListener('click', e => { if (!e.isTrusted) return;")


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(site, "SETTLE_MS", 200)
    monkeypatch.setattr(site, "LIST_WAIT_MS", 1500)
    monkeypatch.setattr(site, "OPEN_WAIT_MS", 2500)
    monkeypatch.setattr(site, "DOWNLOAD_WAIT_MS", 4000)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        try:
            # PP_CHANNEL=chromium runs them in the whole browser, whose PDF
            # viewer shows a PDF where the headless one downloads it.
            chromium = pw.chromium.launch(channel=os.environ.get("PP_CHANNEL"), args=[
                "--disable-background-networking",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"])
        except Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise
        try:
            yield chromium
        finally:
            chromium.close()


class Shared:
    """The browser's own session, shared by the app and the pages made up
    here. A load is shown to the app first, as it would be, and answered from
    here where the app lets it go on. Playwright's own routes answer before
    the app is asked, and two such sessions are asked in no fixed order."""

    def __init__(self, browser):
        self.real, self.app = browser.new_browser_cdp_session(), None
        self.pages, self.waiting, self.given, self.others = {}, {}, {}, []
        self.real.on("Fetch.requestPaused", self.paused)
        self.real.send("Fetch.enable", {"patterns": [{"urlPattern": "http*"}]})

    def on(self, name, handler):
        if name == "Fetch.requestPaused":
            self.app = handler
        else:
            self.others.append((name, handler))
            self.real.on(name, handler)

    def detach(self):
        self.app = None
        while self.others:
            self.real.remove_listener(*self.others.pop())

    def send(self, method, params=None):
        if method == "Fetch.enable":
            return None
        if method == "Fetch.continueRequest":
            return self.answer(params["requestId"], params.get("interceptResponse"))
        if method == "Fetch.continueResponse":
            return self.give(params["requestId"], params["responseHeaders"])
        return self.real.send(method, params)

    def paused(self, event):
        try:
            tabs = {t["targetId"]: t for t in self.real.send("Target.getTargets")["targetInfos"]}
            self.waiting[event["requestId"]] = event, self.pages.get(
                tabs.get(event.get("frameId"), {}).get("browserContextId"))
            if self.app and event.get("resourceType") == "Document":
                self.app(event)
            else:
                self.answer(event["requestId"])
        except Error:
            pass                # its tab is gone

    def answer(self, asked, shown=False):
        if asked in self.given:
            return self.give(asked)
        event, page = self.waiting.pop(asked)
        given = page(event["request"]) if page else (404, "text/plain", b"", {})
        if given is None:
            return              # never answered
        status, kind, body, more = given
        heads = [{"name": k, "value": v} for k, v in {"Content-Type": kind, **more}.items()]
        self.given[asked] = status, body, heads
        if shown and self.app:
            self.app(dict(event, responseStatusCode=status, responseHeaders=heads))
        else:
            self.give(asked)

    def give(self, asked, heads=None):
        status, body, own = self.given.pop(asked)
        self.real.send("Fetch.fulfillRequest", {
            "requestId": asked, "responseCode": status, "body": base64.b64encode(body).decode(),
            "responseHeaders": heads or own})


@pytest.fixture
def opened(browser, monkeypatch):
    contexts, shared = [], Shared(browser)
    monkeypatch.setattr(browser, "new_browser_cdp_session", lambda: shared)

    def open_page(html=None, at=None):
        context = browser.new_context(accept_downloads=True)
        contexts.append(context)
        context.given, context.asked, context.sent = [], [], []
        page = context.new_page()
        own = context.new_cdp_session(page)
        mine = own.send("Target.getTargetInfo")["targetInfo"]["browserContextId"]
        own.detach()

        def answer(request):
            """(status, kind, body, further headers) for one request, or None."""
            url, method = request["url"], request["method"]
            context.asked.append(url)
            context.sent.append((method, url, request.get("postData")))
            if "/away/" in url:
                return 302, "text/html", b"", {"Location": "https://elsewhere.invalid/f/1"}
            if "/stall/" in url:
                return None
            pdf = pdf_of(re.split(r"[?#]", url)[0].rsplit("/", 1)[-1])
            if url.startswith(("https://elsewhere.invalid/", "https://apiint.santanderbank.com/")):
                return 200, "application/pdf", pdf, {
                    "Content-Disposition": 'attachment; filename="s.pdf"'}
            if "/once/" in url:
                # A PDF given once, and as the real one only to the request
                # its page makes, a form's POST or one with a spent token.
                want = "POST" if "/post/" in url else "GET"
                first = url not in context.given
                context.given.append(url)
                if first and method == want:
                    return 200, "application/pdf", pdf, {}
                return 403, "text/html", b"no", {}
            if "/pdf/" in url:
                return 200, "application/pdf", pdf, {}
            # `at` gives a page of its own to an address that holds a word.
            own = next((h for word, h in (at or {}).items() if word in url), None)
            if isinstance(own, tuple):
                return own
            return 200, "text/html; charset=utf-8", (own or html or page_html()).encode(), {}

        shared.pages[mine] = answer
        page.goto(HOME)
        return page

    yield open_page
    for context in contexts:
        context.close()
    shared.real.detach()


# -- the list ----------------------------------------------------------------

def test_every_row_is_listed(opened):
    page = opened()
    assert site.collect_documents(page) == [
        {"title": "E-Statement", "date": "2026-11-30", "document_id": "900000003", "listed_account": ""},
        {"title": "E-Statement", "date": "2026-10-31", "document_id": "900000002", "listed_account": ""},
        {"title": "E-Statement", "date": "2026-09-30", "document_id": "900000001", "listed_account": ""}]
    assert site.shows_statements(page)
    assert page.evaluate("window.clicks") == []


def test_a_period_filter_keeps_only_its_dates(opened):
    got = site.collect_documents(opened(), keep=lambda d: d < "2026-10-15")
    assert [d["document_id"] for d in got] == ["900000001"]


def test_rows_that_arrive_late_are_waited_for(opened, monkeypatch):
    monkeypatch.setattr(site, "LIST_WAIT_MS", 6000)
    page = opened()
    page.evaluate("""() => { const b = document.querySelector('tbody'), h = b.innerHTML;
      b.innerHTML = ''; setTimeout(() => { b.innerHTML = h; }, 900); }""")
    assert len(site.collect_documents(page)) == 3


def test_a_page_without_the_table_says_what_to_open(opened):
    page = opened("<main><h1>Accounts</h1></main>")
    assert not site.shows_statements(page)
    with pytest.raises(site.ListStopped, match="Statements & Documents"):
        site.collect_documents(page)


def test_an_empty_table_stops(opened):
    with pytest.raises(site.ListStopped, match="no statements"):
        site.collect_documents(opened(page_html(rows=[])))


def test_a_sign_in_page_stops_as_signed_out(opened):
    page = opened(page_html(extra='<input type="password">'))
    with pytest.raises(site.SessionExpired):
        site.collect_documents(page)


@pytest.mark.parametrize("rows, said", [
    ([("E-Statement", "900000003", "the 30th")], "date"),
    ([("E-Statement", "12-AB", "Nov 30, 2026")], "statement ID"),
    ([ROWS[0], ROWS[0]], "twice"),
])
def test_a_row_that_does_not_read_stops_the_list(opened, rows, said):
    with pytest.raises(site.ListStopped, match=said):
        site.collect_documents(opened(page_html(rows=rows)))


@pytest.mark.parametrize("extra", [
    "<button>Show more</button>", "<button>Load more statements (12)</button>",
    "<a href='#'>Older statements</a>",
    "<ul class='pagination'><li><a href='#'>1</a></li><li><a href='#'>2</a></li></ul>",
    "<nav class='pagination'><button aria-label='Next page'>&gt;</button></nav>",
    "<p>Showing 1 to 3 of 25 entries</p>",
])
def test_a_list_with_more_behind_it_is_not_called_whole(opened, extra):
    with pytest.raises(site.ListStopped, match="not read whole"):
        site.collect_documents(opened(page_html(extra=extra)))


@pytest.mark.parametrize("extra", [
    "<a href='#'>Learn more</a>", "<p>Showing 1 to 3 of 3 entries</p>",
    "<ul class='pagination'><li><a href='#'>1</a></li></ul>",
    "<nav class='pagination'><button disabled>Next</button></nav>",
])
def test_an_ordinary_page_is_whole(opened, extra):
    assert len(site.collect_documents(opened(page_html(extra=extra)))) == 3


ICONS = {
    "alt": '<img alt="E-Statement" src="data:,">',
    "aria-label": '<i role="img" aria-label="E-Statement"></i>',
    "title": '<span class="icon" title="E-Statement"></span>',
    "style": '<style>.es::before{content:"E-Statement"}</style><i class="es"></i>',
    "shadow": '<x-tag><template shadowrootmode="open"><b>E-Statement</b></template></x-tag>',
}


@pytest.mark.parametrize("cell", ICONS.values(), ids=ICONS)
def test_a_status_shown_as_an_icon_is_read_by_its_label(opened, cell):
    page = opened(page_html(rows=[(cell, i, d) for _, i, d in ROWS]))
    assert [d["title"] for d in site.collect_documents(page)] == ["E-Statement"] * 3


def test_a_status_that_says_nothing_is_described_without_a_value(opened):
    page = opened(page_html(rows=[('<i class="icon-secret"></i>', i, d) for _, i, d in ROWS]))
    listed = site.collect_documents(page)
    assert not listed and listed.unread.reason == "a row showed no status"
    table = site.table_shape(page)["tables"][0]
    assert table["status_unread"] == 3 and table["left_by_hand"] == 0 and table["status_cell"] == ["i class"]


# -- one PDF -----------------------------------------------------------------

def take(page, out, doc_id="900000002", date="2026-10-31", title="E-Statement"):
    return site.download_document(page, title, date, out, document_id=doc_id)


def test_the_rows_own_link_gives_the_rows_own_pdf(opened, tmp_path):
    page, out = opened(), tmp_path / "s.pdf"
    assert take(page, out)
    assert b"statement 900000002" in out.read_bytes()
    assert page.evaluate("window.clicks") == ["900000002"]


@pytest.mark.parametrize("host, kept", [("apiint.santanderbank.com", True),
                                        ("elsewhere.invalid", False)])
def test_a_download_is_kept_only_from_santander(opened, tmp_path, host, kept):
    page, out = opened(), tmp_path / "s.pdf"
    page.evaluate("h => { window.deliver = id => { location.href = `https://${h}/f/${id}`; }; }", host)
    if kept:
        assert take(page, out) and b"900000002" in out.read_bytes()
    else:
        with pytest.raises(pressing.NoAnswer):
            take(page, out)
        assert not out.exists()


@pytest.mark.parametrize("js, fact", [
    ("() => { window.deliver = () => {}; }", {"downloads": 0, "new_tabs": 0, "dialogs": 0}),
    ("() => { window.deliver = () => document.body.insertAdjacentHTML('beforeend',"
     " '<div role=dialog>Choose a format</div>'); }",
     {"downloads": 0, "new_tabs": 0, "dialogs": 1}),
    ("() => { window.deliver = () => { window.open('about:blank'); }; }",
     {"downloads": 0, "new_tabs": 1, "dialogs": 0}),
])
def test_a_press_with_no_download_stops_and_says_what_came(opened, tmp_path, js, fact):
    page, out = opened(), tmp_path / "s.pdf"
    page.evaluate(js)
    with pytest.raises(pressing.NoAnswer) as stop:
        take(page, out)
    assert {k: stop.value.facts[k] for k in fact} == fact
    assert not out.exists() and page.evaluate("window.clicks") == ["900000002"]


def test_a_statement_no_longer_listed_presses_nothing(opened, tmp_path):
    page = opened()
    for doc_id, date in (("900000009", "2026-10-31"), ("900000002", "2026-11-30")):
        with pytest.raises(site.ListStopped, match="no longer"):
            take(page, tmp_path / "s.pdf", doc_id, date)
    assert page.evaluate("window.clicks") == []


def test_a_turned_off_link_is_left(opened, tmp_path, monkeypatch):
    monkeypatch.setattr(pressing, "PRESS_MS", 800)
    page = opened()
    page.evaluate("document.querySelector('[data-id=\"900000002\"]').setAttribute('aria-disabled', 'true')")
    assert take(page, tmp_path / "s.pdf") is None
    assert page.evaluate("window.clicks") == []


@pytest.mark.parametrize("address", ["/away/1", "https://elsewhere.invalid/f/1"])
def test_the_statements_tab_never_loads_another_site(opened, tmp_path, address):
    """By its first address or by a redirect, which no Playwright route sees."""
    page, out = opened(), tmp_path / "s.pdf"
    page.evaluate("u => { window.deliver = () => { location.href = u; }; }", address)
    with pytest.raises(pressing.NoAnswer) as stop:
        take(page, out)
    assert stop.value.reason == "the press opened another site"
    assert stop.value.facts["off_site"] == 1 and not out.exists()
    assert not any("elsewhere" in url for url in page.context.asked)
    assert site.shows_statements(page)


def test_a_mortgage_tab_to_another_site_is_not_loaded(opened, tmp_path):
    page, out = opened(), tmp_path / "s.pdf"
    page.evaluate("() => { window.deliver = () => { window.open('https://elsewhere.invalid/f/1'); }; }")
    with pytest.raises(pressing.NoAnswer):
        take(page, out)
    assert not any("elsewhere" in url for url in page.context.asked)


@pytest.mark.parametrize("js", ["window.open('/away/1')", "window.open('/away/1', '', 'noopener')"])
def test_a_mortgage_tab_sent_on_to_another_site_is_not_loaded(opened, tmp_path, js):
    page, out = opened(), tmp_path / "s.pdf"
    page.evaluate("() => { window.deliver = () => { %s; }; }" % js)
    with pytest.raises(pressing.NoAnswer) as stop:
        take(page, out)
    assert stop.value.reason == "the press opened another site"
    assert any("/away/" in url for url in page.context.asked)
    assert not any("elsewhere" in url for url in page.context.asked) and not out.exists()


def test_an_id_drawn_anew_in_another_row_is_not_pressed(opened, tmp_path, monkeypatch):
    page, real = opened(), pressing.click_when_clear

    def press(page, *args, **kwargs):
        page.evaluate("""() => { const [a, b] = document.querySelectorAll('tbody a');
          const spot = b.parentElement; a.parentElement.append(b); spot.append(a); }""")
        return real(page, *args, **kwargs)
    monkeypatch.setattr(pressing, "click_when_clear", press)
    with pytest.raises(pressing.NoAnswer) as stop:
        take(page, tmp_path / "s.pdf")
    assert stop.value.reason == "the row changed as it was pressed"
    assert page.evaluate("window.clicks") == []


def test_an_id_that_would_submit_a_form_is_not_pressed(opened, tmp_path):
    page = opened()
    page.evaluate("""() => { const a = document.querySelector('[data-id="900000002"]');
      a.outerHTML = '<form action="/x"><button data-id="900000002">900000002</button></form>'; }""")
    with pytest.raises(site.ListStopped) as stop:
        take(page, tmp_path / "s.pdf")
    assert stop.value.reason == "the statement control is no plain control"
    assert page.evaluate("window.clicks") == []


# -- the guard ---------------------------------------------------------------

@pytest.mark.parametrize("label", [
    "Pay", "Make a payment", "Transfer", "Send money with Zelle", "Autopay", "Request payoff",
    "Payoff statement", "Pay extra principal", "Refinance", "Edit profile", "Go paperless",
    "Enroll in E-Statements", "Cancel", "Submit", "Log out", "Order a paper statement",
    "Dispute a charge", "Balance transfer", "", "900000002", "Something new",
])
def test_the_guard_refuses(label):
    assert not site.is_safe_control(label)


@pytest.mark.parametrize("label", ["E-Statement", "eStatement", "Statement", "Credit Card Statement",
                                   "Tax Form 1098", "Escrow Analysis", "1099-INT"])
def test_the_guard_passes_a_documents_status(label):
    assert site.is_safe_control(label) and not site.leaves_alone(label)


@pytest.mark.parametrize("label, ok", [("900000002", True), (" 900000002 ", True), ("900000003", False),
                                       ("Pay 900000002", False), ("", False)])
def test_only_the_statements_own_id_is_its_link(label, ok):
    assert site.is_statement_link(label, "900000002") is ok


@pytest.mark.parametrize("url, ok", [
    ("https://rolb.santanderbank.com/OnlineBanking/#", True),
    ("https://apiint.santanderbank.com/x", True),
    ("http://rolb.santanderbank.com/", False),
    ("https://rolb.santanderbank.com.elsewhere.invalid/", False),
    ("https://meine.openbank.de/", False),
])
def test_only_santanders_own_hosts_are_safe(url, ok):
    assert site.is_safe_url(url) is ok


@pytest.mark.parametrize("url, ok", [
    ("blob:https://rolb.santanderbank.com/1-2", True), ("blob:https://elsewhere.invalid/1", False),
    ("data:application/pdf;base64,AA", True), ("data:text/html,x", False), (None, False),
])
def test_where_a_download_may_come_from(url, ok):
    assert site.from_santander(url) is ok


# -- whole runs --------------------------------------------------------------

@pytest.fixture
def run(tmp_path, monkeypatch):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"owner": "Dana Example", "output_dir": str(tmp_path / "out"),
                               "profile_dir": str(tmp_path / "profile"),
                               "delay_min_seconds": 0, "delay_max_seconds": 0}), encoding="utf-8")

    def go(page, *args, pages=None):
        conf = json.loads(cfg.read_text(encoding="utf-8"))
        conf["statement_pages"] = pages or [site.which_list(page) or "mortgage"]
        cfg.write_text(json.dumps(conf), encoding="utf-8")

        def its_page(self):
            self._work_page = page
            return page
        monkeypatch.setattr(docs.App, "page", its_page)
        return docs.main([*args, "--config", str(cfg)])
    go.out = tmp_path / "out"
    return go


def test_a_run_saves_each_once_and_a_second_run_saves_none(opened, run, capsys):
    page = opened()
    assert run(page, "--all") == 0
    saved = sorted(p.name for p in (run.out / "Statements").iterdir())
    assert saved == [f"{d} Santander Bank Statement.pdf"
                     for d in ("2026-09-30", "2026-10-31", "2026-11-30")]
    assert run(page, "--all") == 0
    assert "Already downloaded" in capsys.readouterr().out
    assert len(page.evaluate("window.clicks")) == 3


def test_an_unknown_status_is_left_by_hand_and_the_rest_are_saved(opened, run, capsys):
    page = opened(page_html(rows=[("Payment Notice", "900000004", "Dec 1, 2026"), *ROWS]))
    assert run(page, "--all") == 0
    assert "Left alone" in capsys.readouterr().out
    assert len(list((run.out / "Statements").iterdir())) == 3
    assert "900000004" not in page.evaluate("window.clicks")


def test_statements_listed_before_their_status_was_read_are_taken_once(opened, run, capsys):
    blank = opened(page_html(rows=[("<i></i>", i, d) for _, i, d in ROWS]))
    with pytest.raises(ListNotRead):
        run(blank, "--pilot", "--max-docs", "1")
    assert "3 document(s) in the mortgage list show no STATUS" in capsys.readouterr().out
    page = opened(page_html(rows=[(ICONS["alt"], i, d) for _, i, d in ROWS]))
    assert run(page, "--pilot", "--max-docs", "1") == 0
    assert page.evaluate("window.clicks") == ["900000003"]
    assert run(page, "--all") == 0
    assert len(list((run.out / "Statements").iterdir())) == 3
    assert len(json.loads((run.out / "discovery.json").read_text(encoding="utf-8"))) == 3


def test_discover_presses_nothing(opened, run, capsys):
    page = opened()
    assert run(page, "--discover") == 0
    assert "Mortgage: 3 document(s)" in capsys.readouterr().out
    assert page.evaluate("window.clicks") == []


def test_diagnose_writes_no_id_or_date(opened, run):
    assert run(opened(), "--diagnose") == 0
    text = "".join(p.read_text(encoding="utf-8") for p in (run.out / "Diagnostics").glob("*.json"))
    assert '"dates_read": 3' in text
    assert not re.search(r"90000000\d", text) and "Dana" not in text


LOANS = "<select aria-label='Mortgage'><option>Loan *1111</option><option>Loan *2222</option></select>"


@pytest.mark.parametrize("extra", [
    LOANS, "<button aria-haspopup='listbox'>Mortgage *1111</button>",
    "<button role='tab'>Loan *1111</button><button role='tab'>Loan *2222</button>",
    "<div role='tablist'><button role='tab'>Primary home</button><button role='tab'>Rental property</button></div>",
    "<div role='tablist'><button role='tab'>Primary Home</button><button role='tab'>Vacation Home</button></div>",
    "<div role='tablist'><button role='tab'>Home loan details</button><button role='tab'>Statements</button></div>",
    "<div><a role='tab' href='#'>12 Elm Street</a><a role='tab' href='#'>The cabin</a></div>",
    "<nav role='tablist'><a role='tab' href='#'>Primary Home</a><a role='tab' href='#'>Rental Property</a></nav>",
    "<nav>%s</nav>" % LOANS, "<header><button aria-haspopup='listbox'>Loan ending in 1111</button></header>"])
def test_a_list_of_one_loan_of_several_is_not_called_whole(opened, run, capsys, extra):
    page = opened(page_html(extra=extra))
    with pytest.raises(ListNotRead):        # so the panel offers no Continue
        run(page, "--all")
    assert "Not all of Santander's statements list was read" in capsys.readouterr().out
    assert page.evaluate("window.clicks") == []
    note = json.loads(next(run.out.rglob("last-listing.json")).read_text(encoding="utf-8"))
    assert note["complete"] is False
    text = next((run.out / "Diagnostics").glob("failure-*.json")).read_text(encoding="utf-8")
    assert "the mortgage list has a picker" in text and "1111" not in text


@pytest.mark.parametrize("extra", [
    "<select><option>10</option><option>25</option></select>",
    "<select><option>All loans</option><option>Loan *1111</option></select>",
    "<header><select><option>English</option><option>Spanish</option></select></header>",
    "<nav><button aria-haspopup='listbox'>Accounts</button></nav>",
    "<nav role='tablist'><a role='tab' href='#'>Statements</a><a role='tab' href='#'>Payments</a></nav>",
    "<div role='tablist'><button role='tab'>Statements</button><button role='tab'>Tax forms</button></div>",
    "<div role='tablist'><button role='tab'>Loans / Tax Forms</button><button role='tab'>Payment history</button></div>",
    "<div role='tablist'><button role='tab'>Primary home</button></div>",
    "<button aria-haspopup='listbox'>Language</button>"])
def test_what_is_no_choice_of_a_loan(opened, extra):
    listed = site.collect_documents(opened(page_html(extra=extra)))
    assert len(listed) == 3 and not listed.unread


def test_nothing_is_read_of_a_field_on_a_page_without_the_list(opened):
    """A sign-in page in another tab is looked at too, to choose a tab."""
    page = opened("<label>User <input role=combobox></label><input aria-haspopup=listbox>")
    page.evaluate("""() => { for (const i of document.querySelectorAll('input'))
      Object.defineProperty(i, 'value', {get() { window.was_read = true; return 'Loan *1111'; }}); }""")
    assert not site.shows_statements(page)
    assert page.evaluate("window.was_read") is None


def test_a_download_the_page_began_before_the_press_is_not_the_statements(opened, tmp_path):
    page, out = opened(), tmp_path / "s.pdf"
    page.evaluate("""() => { const d = document.createElement('div');
      d.style = 'position:fixed;inset:0;background:#fffa'; d.textContent = 'In progress...';
      document.body.append(d); window.deliver = () => {};
      setTimeout(() => { location.href = 'https://apiint.santanderbank.com/f/9'; }, 600);
      setTimeout(() => d.remove(), 1800); }""")
    with pytest.raises(pressing.NoAnswer) as stop:
        take(page, out)
    assert stop.value.facts["downloads"] == 0 and not out.exists()


@pytest.mark.parametrize("tabs, saved", [(0, True), (1, True), (2, False)])
def test_a_download_beside_more_than_one_new_tab_is_not_saved(opened, tmp_path, tabs, saved):
    page, out = opened(), tmp_path / "s.pdf"
    page.evaluate("""n => { window.deliver = id => { for (let i = 0; i < n; i++) window.open('about:blank');
      location.href = 'https://apiint.santanderbank.com/f/' + id; }; }""", tabs)
    if saved:
        assert take(page, out)
        return
    with pytest.raises(pressing.NoAnswer) as stop:
        take(page, out)
    assert stop.value.reason == "a new tab could not be matched to the press" and not out.exists()


def test_records_signed_in_pages_are_no_sign_in():
    """Record leaves a sign-in's address unread, and these are none."""
    assert not [u for u in site.URLS.values() if sign_in_address(u)]


def test_an_unsaved_statement_the_list_no_longer_shows_stays_pending(opened, run, capsys):
    """Taken away, renamed, or on a page that was passed over."""
    old = page_html(rows=[("E-Statement", "900000009", "Dec 31, 2026"), *ROWS])
    assert run(opened(old), "--discover") == 0
    page = opened()
    assert run(page, "--discover", "--year", "2025") == 0
    assert "found earlier" not in capsys.readouterr().out   # another year's list says nothing of it
    with pytest.raises(ListNotRead):
        run(page, "--all")
    assert "1 document(s) found earlier and not saved yet are not in the list" in capsys.readouterr().out
    assert len(known(run)) == 4 and not listed_whole(run)
    # It does not block the rest, in this run or a Resume.
    assert len(list((run.out / "Statements").iterdir())) == 3
    with pytest.raises(ListNotRead):
        run(page, "--resume")
    text = "".join(p.read_text(encoding="utf-8") for p in (run.out / "Diagnostics").glob("failure-*.json"))
    assert "earlier statements are missing from the list" in text and "900000009" not in text
    # The list shows it again, so it is saved and the list is whole.
    assert run(opened(old), "--all") == 0
    assert len(list((run.out / "Statements").iterdir())) == 4 and listed_whole(run)
    # A saved one may leave the list.
    assert run(page, "--all") == 0 and listed_whole(run)


def test_a_resume_after_another_year_says_what_it_passed_over(opened, run, capsys):
    """The other year's run leaves the list noted as whole, as it was before."""
    rows = [("E-Statement", "900000005", "Nov 30, 2026"), ("E-Statement", "900000004", "Oct 31, 2026"),
            ("E-Statement", "900000001", "Nov 30, 2025")]
    old, page = opened(page_html(rows=rows)), opened(page_html(rows=rows[:2]))
    assert run(old, "--discover") == 0
    with pytest.raises(ListNotRead):
        run(page, "--discover", "--year", "2025")
    assert run(page, "--pilot", "--max-docs", "1", "--year", "2026") == 0 and listed_whole(run)
    assert run(page, "--resume", "--year", "2026") == 0     # it saves the other
    for _ in range(2):
        capsys.readouterr()
        with pytest.raises(ListNotRead):
            run(page, "--resume")
        said = capsys.readouterr().out
        assert "1 document(s) without a PDF are passed over, since the list did not show them" in said
        assert "everything in scope is complete" not in said and not listed_whole(run)
    assert run(old, "--all") == 0 and listed_whole(run)
    assert run(old, "--resume") == 0
    assert len(list((run.out / "Statements").iterdir())) == 3


def listed_whole(run):
    return json.loads(next(run.out.rglob("last-listing.json")).read_text(encoding="utf-8"))["complete"]


def test_the_owners_name_is_private_in_every_file_to_share(opened, run, tmp_path):
    """May is a month on the fixed list, and a name in an address."""
    cfg = tmp_path / "config.json"
    conf = dict(json.loads(cfg.read_text(encoding="utf-8")), owner="May Example")
    cfg.write_text(json.dumps(conf), encoding="utf-8")
    assert run(opened(), "--discover") == 0
    assert "may" not in api_census.path_shape("https://rolb.santanderbank.com/profile/May").lower()


def test_a_run_keeps_to_the_tab_it_began_in(opened, tmp_path, monkeypatch, capsys):
    """Another tab of the same browser can be another customer's."""
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"owner": "", "output_dir": str(tmp_path / "out")}), encoding="utf-8")
    page = opened()
    app = docs.App(docs.build_parser().parse_args(["--all", "--config", str(cfg)]))
    app._cdp_mode = True
    monkeypatch.setattr(app, "browser", lambda: page.context)
    assert app._on_its_site() is page
    theirs = page.context.new_page()
    theirs.goto("https://rolb.santanderbank.com/OnlineBanking/#theirs")
    assert app._on_its_site() is page
    page.close()
    with pytest.raises(SystemExit):
        app._on_its_site()
    assert "Another tab may be signed in as somebody else" in capsys.readouterr().out
    assert theirs.url.endswith("#theirs")


def known(run):
    return json.loads((run.out / "discovery.json").read_text(encoding="utf-8"))


# -- facts that must not drift -----------------------------------------------

def test_the_example_config_names_this_apps_own_port():
    cfg = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert cfg["cdp_url"] == f"http://127.0.0.1:{PORT}"
    assert f"port {PORT}" in (APP / "login.bat").read_text(encoding="utf-8")


def test_file_names_and_folders_are_unchanged(tmp_path):
    storage.set_filename_owner("")
    assert storage.build_pdf_filename("2026-01-02", "Statement", "") == \
        "2026-01-02 Santander Bank Statement.pdf"
    paths = storage.Paths(tmp_path)
    assert paths.document_index_csv.name == "Santander Bank Document Index.csv"
    paths.ensure()
    assert sorted(p.name for p in tmp_path.iterdir() if p.is_dir()) == [
        "Backups", "Diagnostics", "Logs", "Manual Review", "Statements"]
    for key in storage.SPEC.routes:
        assert paths.folder_for(key).is_dir()
