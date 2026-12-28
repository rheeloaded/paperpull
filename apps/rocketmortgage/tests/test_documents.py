"""The Documents list and its PDFs, read from an invented page.

The page has the shape a recording and a person described: one table with
Name, Category and Date added, fifteen rows to a page, a nav of arrows, a
"1-15 of 32" beside it, and each name a link that opens a PDF in a new tab.
Every loan number, id, title and date here is made up.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rocketmortgage_docs as app_mod
import rocketmortgage_site as site

URL = "https://rocket.com/mortgage/servicing/0000000001/documents"
LOAN = "000000042"
MONTHS = ("January February March April May June July August September October "
          "November December").split()


def href(n, loan=LOAN, host="https://rocket.com"):
    return (f"{host}/mortgage/servicing/documents/view/api/v1/download/loans/{loan}"
            f"/documents/Group/statements?doc_guid={{fake-{n}}}.pdf&brand_name=XX&doc_name={loan}-{n}.pdf")


def old_href(n, loan=LOAN):
    """The form older documents are listed at."""
    return (f"https://rocket.com/mortgage/servicing/documents/view/api/v1/download/loans/{loan}"
            f"/documents/DocumentsFileTransfer/{500000 + n}")


def rows(count=32):
    out = [["Escrow analysis statement", "Escrow", "Feb 3, 2031", href(900)],
           ["1098 (Rocket Mortgage)", "Year end tax forms", "Jan 9, 2031", href(901)],
           ["Federal privacy notice", "Other Documents", "Jan 8, 2031", href(902)]]
    for n in range(count - len(out)):
        month = MONTHS[11 - n % 12]
        out.append([f"{month} mortgage statement", "Mortgage statements",
                    f"{month[:3]} 8, {2030 - n // 12}", href(n)])
    return out


HTML = """<!doctype html><title>Documents</title>
<header><a href="/pay" onclick="window.pressed='pay'">Make a payment</a></header>
<main><table aria-label="Documents">
<thead><tr><th>Name</th><th>Category</th><th>Date added</th><th></th></tr></thead>
<tbody></tbody></table>
<nav aria-label="Pagination"><span id="range"></span><div>
<button aria-label="Go to first page"></button><button aria-label="Go to previous page"></button>
<button aria-label="Go to next page"></button><button aria-label="Go to last page"></button>
</div></nav></main>
<script>
window.rows = ROWS; window.at = START; window.size = 15;
const [first, previous, next, last] = document.querySelectorAll('nav button');
function render() {
  const pages = Math.ceil(rows.length / size), from = at * size;
  document.querySelector('tbody').replaceChildren(...rows.slice(from, from + size).map(r => {
    const tr = document.createElement('tr');
    tr.innerHTML = '<td><a target="_blank"><span></span></a></td><td></td><td></td><td><i>x</i></td>';
    const a = tr.querySelector('a');
    a.href = r[3]; a.setAttribute('aria-label', r[0] + ' (opens in new tab)');
    a.onclick = () => { window.pressed = 'document'; return false; };
    a.firstChild.textContent = r[0];
    tr.children[1].textContent = r[1]; tr.children[2].textContent = r[2];
    return tr;
  }));
  document.querySelector('#range').textContent =
    (from + 1) + '-' + Math.min(from + size, rows.length) + ' of ' + rows.length;
  first.disabled = previous.disabled = at === 0;
  next.disabled = last.disabled = at === pages - 1;
}
first.onclick = () => { at = 0; render(); };
previous.onclick = () => { at--; render(); };
next.onclick = () => { at++; setTimeout(render, 30); };
last.onclick = () => { at = Math.ceil(rows.length / size) - 1; render(); };
render();
</script>"""


@pytest.fixture(scope="module")
def browser():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as driver:
        launched = driver.chromium.launch()
        try:
            yield launched
        finally:
            launched.close()


@pytest.fixture
def open_page(browser, monkeypatch):
    monkeypatch.setattr(site, "PAGE_WAIT_MS", 1500)
    contexts = []

    def open_(listed=None, start=0, url=URL, change=lambda html: html):
        context = browser.new_context()
        contexts.append(context)
        html = change(HTML.replace("ROWS", json.dumps(rows() if listed is None else listed))
                      .replace("START", str(start)))
        context.route("**/*", lambda route: route.fulfill(body=html, content_type="text/html"))
        page = context.new_page()
        page.goto(url)
        return page

    site.forget_list()
    yield open_
    site.forget_list()
    for context in contexts:
        context.close()


# -- the list ------------------------------------------------------------------

@pytest.mark.parametrize("start", [0, 1, 2])
def test_every_page_is_read_whichever_page_was_left_open(open_page, start):
    page = open_page(start=start)
    docs = site.collect_documents(page)
    assert len(docs) == 32
    assert len({d["document_id"] for d in docs}) == 32
    assert docs[0] == {"title": "Escrow analysis statement", "group": "Escrow", "date": "2031-02-03",
                       "account": "Loan 0042", "document_id": docs[0]["document_id"]}
    # Neither a document nor anything else on the page was pressed.
    assert page.evaluate("window.pressed") is None


def test_older_documents_are_read_and_fetched_at_their_own_form_of_address(open_page, monkeypatch, tmp_path):
    listed = rows()
    for n in range(9, 32):
        listed[n][3] = old_href(n)
    listed[30][:2] = ["Closing package (signed)", "Your application documents"]
    listed[31][:2] = ["Closing package (client)", "Your application documents"]
    page = open_page(listed)
    docs = site.collect_documents(page)
    assert len({d["document_id"] for d in docs}) == 32
    assert docs[31]["group"] == "Your application documents"
    asked = []
    monkeypatch.setattr(type(page.request), "get", lambda self, url, **k: asked.append(url) or answer())
    monkeypatch.setattr(site.intake, "body", lambda r: r.body())
    monkeypatch.setattr(site.pdf_reader, "page_texts", lambda *a, **k: [""])
    assert site.download_document(page, docs[20]["document_id"], tmp_path / "a.pdf")
    assert asked == [old_href(20)]


def test_the_same_documents_have_the_same_ids_on_the_next_run(open_page):
    first = [d["document_id"] for d in site.collect_documents(open_page())]
    changed = [[*r[:3], r[3].replace("fake-", "other-")] for r in rows()]
    assert [d["document_id"] for d in site.collect_documents(open_page(changed))] == first


def test_two_documents_of_one_name_and_day_are_both_kept(open_page):
    twin = ["Escrow analysis statement", "Escrow", "Feb 3, 2031"]
    a, b = [*twin, href(1)], [*twin, href(2)]
    ids = {d["document_id"] for d in site.collect_documents(open_page([a, b]))}
    assert len(ids) == 2
    # Whichever comes first on the page, each keeps its own id.
    assert {d["document_id"] for d in site.collect_documents(open_page([b, a]))} == ids


def test_nothing_listed_carries_the_loan_number_or_an_address(open_page):
    text = json.dumps(site.collect_documents(open_page()))
    assert LOAN not in text and "http" not in text and "guid" not in text


@pytest.mark.parametrize("change", [
    # Fewer rows than the range says.
    lambda h: h.replace("rows.slice(from, from + size)", "rows.slice(from, from + size - 1)"),
    # A total that changes between pages.
    lambda h: h.replace("' of ' + rows.length", "' of ' + (rows.length + at)"),
    # The next page shows the same documents under a new range.
    lambda h: h.replace("rows.slice(from, from + size)", "rows.slice(0, Math.min(size, rows.length - from))"),
    # Next is off though more is left.
    lambda h: h.replace("next.disabled = last.disabled = at === pages - 1", "next.disabled = true"),
    # No range to count against.
    lambda h: h.replace('<span id="range">', '<span id="range" hidden>'),
    # Two tables that both read as the documents.
    lambda h: h.replace("</main>", "</main><table><thead><tr><th>Name</th><th>Category</th>"
                                   "<th>Date added</th></tr></thead><tbody></tbody></table>"),
    # The arrows are not named, so which is which would be a guess.
    lambda h: h.replace('aria-label="Go to next page"', ""),
    # A press that would pay, whatever its label also says.
    lambda h: h.replace('aria-label="Go to next page"', 'aria-label="Go to next page" title="Pay now"'),
    # Next is in a form.
    lambda h: h.replace("<nav", "<form><nav").replace("</nav>", "</nav></form>"),
    # Next would leave the Documents page.
    lambda h: h.replace('<button aria-label="Go to next page"></button>',
                        '<a aria-label="Go to next page" href="/mortgage/pay">n</a>'
                        '<button hidden></button>'),
])
def test_a_list_that_cannot_be_proved_whole_is_no_list(open_page, change):
    page = open_page(change=change)
    with pytest.raises(site.ListStopped):
        site.collect_documents(page)
    assert page.evaluate("window.pressed") is None


@pytest.mark.parametrize("column,value", [
    (0, ""), (2, "soon"), (2, ""),
    (3, "https://elsewhere.example/a.pdf"),
    (3, "https://rocket.com/mortgage/servicing/documents/delete/1"),
    (3, "http://rocket.com" + href(1)[len("https://rocket.com"):]),
    (3, href(1).replace("doc_guid", "other")),
    (3, old_href(1) + "?next=1"),
    (3, old_href(1).replace("DocumentsFileTransfer", "Elsewhere")),
    (3, old_href(1) + "/delete"),
    (3, old_href(1, loan="000000077")),
    (3, href(1, loan="000000077")),     # another loan's document
    (3, href(0)),                       # the same file twice
])
def test_a_row_that_cannot_be_trusted_stops_the_list(open_page, column, value):
    listed = rows(20)
    listed[4][column] = value
    with pytest.raises(site.ListStopped):
        site.collect_documents(open_page(listed))


def test_an_empty_list_is_not_taken_for_an_account_with_no_documents(open_page):
    with pytest.raises(site.ListStopped):
        site.collect_documents(open_page([]))


def test_a_stop_says_nothing_from_the_page(open_page):
    listed = rows(3)
    listed[0][2] = "SECRET-DATE"
    with pytest.raises(site.ListStopped) as stop:
        site.collect_documents(open_page(listed))
    assert not str(stop.value) and site.last_stop()
    assert "SECRET" not in site.last_stop() and LOAN not in site.last_stop()


@pytest.mark.parametrize("column,value,said", [
    (0, "", "it has no name"),
    (2, "SECRET 7", "its date is written as <letters+digits+space>"),
    (3, "https://secret.example/a", "its link is <another host>/<letters> with no known key"),
    (3, "https://rocket.com/mortgage/servicing/documents/SECRET%207/99?doc_guid=SECRET&secret=1",
     "its link is rocket.com/mortgage/servicing/documents/<letters+digits+percent>/<digits> "
     "with doc_guid and 1 other"),
])
def test_a_stop_says_which_rows_and_what_was_wrong_but_not_what_they_hold(open_page, column, value, said):
    listed = rows(20)
    listed[4][column] = listed[6][column] = value
    with pytest.raises(site.ListStopped) as stop:
        site.collect_documents(open_page(listed))
    assert not str(stop.value)
    text = site.last_stop()
    assert text == "2 of the 15 rows on this page could not be read. Row 5, 7: %s." % said
    assert "secret" not in text.lower() and LOAN not in text


@pytest.mark.parametrize("url", ["https://rocket.com/mortgage/servicing/0000000001/payments",
                                 "https://rocket.com/", "https://elsewhere.example/documents"])
def test_the_list_is_read_only_on_the_documents_page(open_page, url):
    with pytest.raises((site.ListStopped, site.SessionExpired)):
        site.collect_documents(open_page(url=url))


def test_a_signed_out_page_is_no_list(open_page):
    page = open_page(change=lambda h: h.replace("</main>", '</main><input type="password">'))
    with pytest.raises(site.SessionExpired):
        site.collect_documents(page)


# -- one PDF -------------------------------------------------------------------

def answer(status=200, kind="application/pdf", body=b"%PDF-1.7 invented"):
    return SimpleNamespace(status=status, headers={"content-type": kind},
                           body=lambda: body, dispose=lambda: None)


@pytest.fixture
def listed(open_page, monkeypatch):
    page = open_page()
    docs = site.collect_documents(page)
    asked = []

    def set_answer(response, text="Loan number: " + LOAN):
        def get(self, url, **options):
            asked.append((url, options))
            return response
        monkeypatch.setattr(type(page.request), "get", get)
        monkeypatch.setattr(site.intake, "body", lambda r: r.body())
        monkeypatch.setattr(site.pdf_reader, "page_texts", lambda *a, **k: [text])
    return SimpleNamespace(page=page, docs=docs, asked=asked, answer=set_answer)


def test_a_document_is_fetched_from_its_own_link_and_nothing_is_pressed(listed, tmp_path):
    listed.answer(answer())
    out = tmp_path / "a.pdf"
    assert site.download_document(listed.page, listed.docs[0]["document_id"], out)
    assert out.read_bytes() == b"%PDF-1.7 invented"
    (url, options), = listed.asked
    assert "fake-900" in url and options["max_redirects"] == 0
    assert listed.page.evaluate("window.pressed") is None


@pytest.mark.parametrize("text,saved", [
    ("Loan number: " + LOAN, True),
    ("Loan Number\n0000-00042", True),
    ("Loan number: ****0042", True),
    ("Loan number: 000000077", False),
    ("No number here at all", True),
    ("", True),
])
def test_a_pdf_that_names_another_loan_is_refused(listed, tmp_path, text, saved):
    listed.answer(answer(), text)
    out = tmp_path / "a.pdf"
    assert site.download_document(listed.page, listed.docs[0]["document_id"], out) is saved
    assert out.exists() is saved
    assert site.last_refusal() == ("" if saved else "wrong")


def test_the_same_file_for_two_statements_is_refused(listed, tmp_path):
    listed.answer(answer())
    one, two = [d for d in listed.docs if d["group"] == "Mortgage statements"][:2]
    assert site.download_document(listed.page, one["document_id"], tmp_path / "1.pdf")
    assert not site.download_document(listed.page, two["document_id"], tmp_path / "2.pdf")
    assert site.last_refusal() == "wrong" and not (tmp_path / "2.pdf").exists()


@pytest.mark.parametrize("response", [
    answer(302, ""), answer(401, ""), answer(403, ""), answer(200, "text/html", b"<html>")])
def test_a_refusal_is_that_documents_own_when_the_list_still_reads(listed, tmp_path, response, monkeypatch):
    listed.answer(response)
    read = []
    monkeypatch.setattr(site, "_read_again", lambda page: read.append(1) or listed.docs)
    assert not site.download_document(listed.page, listed.docs[0]["document_id"], tmp_path / "a.pdf")
    assert read == [1] and site.last_refusal() == "refused"
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("stop", [site.SessionExpired, site.ListStopped])
def test_a_refusal_with_no_list_behind_it_stops_the_run(listed, tmp_path, monkeypatch, stop):
    listed.answer(answer(403, ""))

    def gone(page):
        raise stop()
    monkeypatch.setattr(site, "_read_again", gone)
    with pytest.raises(stop):
        site.download_document(listed.page, listed.docs[0]["document_id"], tmp_path / "a.pdf")


@pytest.mark.parametrize("response,why", [
    (answer(500, ""), "refused"), (answer(200, "application/pdf", b"not one"), "unreadable")])
def test_a_file_that_is_no_pdf_is_never_saved(listed, tmp_path, response, why):
    listed.answer(response)
    assert not site.download_document(listed.page, listed.docs[0]["document_id"], tmp_path / "a.pdf")
    assert site.last_refusal() == why and not list(tmp_path.iterdir())


def test_a_rate_limit_stops_the_run(listed, tmp_path):
    listed.answer(answer(429, ""))
    with pytest.raises(site.ListStopped):
        site.download_document(listed.page, listed.docs[0]["document_id"], tmp_path / "a.pdf")


def test_a_document_the_list_no_longer_holds_is_not_fetched(listed, tmp_path):
    listed.answer(answer())
    with pytest.raises(site.ListStopped):
        site.download_document(listed.page, "gone", tmp_path / "a.pdf")
    assert listed.asked == []


# -- the run -------------------------------------------------------------------

def make_app(tmp_path, monkeypatch, *argv, types=("Statement", "Tax Document")):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "document_types": list(types), "min_pdf_bytes": 5, "pilot_count": 5,
        "delay_min_seconds": 0, "delay_max_seconds": 0}), encoding="utf-8")
    monkeypatch.setattr(app_mod.App, "_setup_logging", lambda self: None)
    app = app_mod.App(app_mod.build_parser().parse_args([*argv, "--config", str(config)]))
    return app


def run(app, monkeypatch, listed):
    monkeypatch.setattr(app, "_on_its_site", lambda: listed.page)
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf", lambda *a, **k: SimpleNamespace(
        ok=True, reason="OK", size_bytes=17, page_count=1, over_limit=""))


def test_a_pilot_honors_its_cap_and_a_repeat_skips_what_it_saved(listed, tmp_path, monkeypatch, capsys):
    bodies = iter(b"%PDF-1.7 " + bytes([65 + n]) for n in range(9))
    response = answer()
    response.body = lambda: next(bodies)
    listed.answer(response)
    for _ in range(2):
        app = make_app(tmp_path, monkeypatch, "--pilot", "--max-docs", "2")
        run(app, monkeypatch, listed)
        app.cmd_pilot()
        app.progress.save(leaving=True)
        app.discovery.save(leaving=True)
    assert len(listed.asked) == 2
    assert app.stats["skipped_completed"] == 2 and app.stats["new_files"] == []
    saved = sorted(p.relative_to(tmp_path / "out").as_posix() for p in (tmp_path / "out").rglob("*.pdf"))
    assert saved == ["Statements/2031-02-03 Rocket Mortgage Escrow Analysis.pdf",
                     "Tax Documents/2031-01-09 Rocket Mortgage 1098 Tax Form.pdf"]
    everything = "".join(p.read_text(encoding="utf-8", errors="ignore")
                         for p in (tmp_path / "out").rglob("*") if p.is_file())
    assert LOAN not in everything and LOAN not in capsys.readouterr().out


@pytest.mark.parametrize("types,kinds", [
    (("Statement", "Tax Document"), {"Statement": 30, "Tax Document": 1}),
    (("Statement", "Tax Document", "Other Document"),
     {"Statement": 30, "Tax Document": 1, "Other Document": 1}),
    # What the first shell wrote in every config, which chose nothing.
    (("Other Document",), {"Statement": 30, "Tax Document": 1}),
])
def test_the_kinds_a_run_lists(listed, tmp_path, monkeypatch, types, kinds):
    app = make_app(tmp_path, monkeypatch, "--discover", types=types)
    run(app, monkeypatch, listed)
    app.cmd_discover()
    got = {}
    for record in app.discovery.data.values():
        got[record["category"]] = got.get(record["category"], 0) + 1
    assert got == kinds
    assert json.loads((tmp_path / "out" / "last-listing.json").read_text())["complete"] is True


def test_a_closing_package_is_kept_only_when_other_documents_are_chosen(tmp_path, monkeypatch):
    doc = {"title": "Closing package (signed)", "group": "Your application documents",
           "date": "2030-01-02", "account": "Loan 0042", "document_id": "a"}
    assert make_app(tmp_path, monkeypatch, "--discover")._record_document(doc) == 0
    app = make_app(tmp_path, monkeypatch, "--discover", types=("Statement", "Other Document"))
    assert app._record_document(doc) == 1
    record, = app.discovery.data.values()
    assert record["category"] == "Other Document" and "Closing" in record["title"]


def test_a_list_that_stops_is_never_noted_whole(open_page, tmp_path, monkeypatch, capsys):
    page = open_page([])
    app = make_app(tmp_path, monkeypatch, "--discover")
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert json.loads((tmp_path / "out" / "last-listing.json").read_text())["complete"] is False
    assert site.last_stop() and site.last_stop() in capsys.readouterr().out
    assert not app.discovery.data


def test_a_refused_document_is_left_for_the_next_run(listed, tmp_path, monkeypatch):
    listed.answer(answer(500, ""))
    app = make_app(tmp_path, monkeypatch, "--pilot", "--max-docs", "1")
    run(app, monkeypatch, listed)
    app.cmd_pilot()
    record, = [r for r in app.progress.data.values()]
    assert record["state"] == "FAILED" or "fail" in record["state"].lower()
    assert not record["downloaded_ok"] and app.stats["failed"] == 1


def test_resume_takes_what_is_left_after_reading_the_list_again(listed, tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, "--discover")
    run(app, monkeypatch, listed)
    app.cmd_discover()
    site.forget_list()      # as a new run starts, with no address known
    listed.answer(answer())
    app = make_app(tmp_path, monkeypatch, "--resume", "--max-docs", "1")
    run(app, monkeypatch, listed)
    app.cmd_resume()
    assert len(app.stats["new_files"]) == 1 and len(listed.asked) == 1


# -- from a sign-in to Documents -------------------------------------------------

HOME = "https://rocket.com/mortgage/servicing/0000000001/home"
LINK = '<a href="/mortgage/servicing/0000000001/documents" onclick="window.pressed=1">Documents</a>'


@pytest.fixture
def signed_in(browser, tmp_path, monkeypatch):
    """A run beside a person's tab that is on another page of the site."""
    monkeypatch.setattr(site, "PAGE_WAIT_MS", 1500)
    contexts = []

    def start(home=LINK, url=HOME, documents=None, *argv):
        context = browser.new_context()
        contexts.append(context)
        listed = HTML.replace("ROWS", json.dumps(rows())).replace("START", "0")

        def serve(route):
            on_list = site.is_documents_url(route.request.url)
            body = (documents or listed) if on_list else "<title>Your loan</title>" + home
            route.fulfill(body=body, content_type="text/html")
        context.route("**/*", serve)
        theirs = context.new_page()
        theirs.goto(url)
        app = make_app(tmp_path, monkeypatch, *(argv or ("--discover",)))
        app._context, app._cdp_mode = context, True
        return SimpleNamespace(app=app, theirs=theirs, context=context)

    site.forget_list()
    yield start
    site.forget_list()
    for context in contexts:
        context.close()


def test_a_run_finds_documents_from_the_page_a_sign_in_ended_on(signed_in, capsys):
    run_ = signed_in()
    run_.app.cmd_discover()
    assert len(run_.app.discovery.data) == 31
    # Their tab was read for the link, never moved and never pressed.
    assert run_.theirs.url == HOME and run_.theirs.evaluate("window.pressed") is None
    assert "0000000001" not in capsys.readouterr().out
    run_.app.close()
    assert run_.context.pages == [run_.theirs]


def test_a_link_drawn_late_is_waited_for(signed_in):
    late = "<nav></nav><script>setTimeout(() => document.querySelector('nav').innerHTML = %s, 700)</script>"
    run_ = signed_in(late % json.dumps(LINK))
    assert site.is_documents_url(run_.app._on_its_site().url)


def test_one_documents_tab_serves_the_whole_run(signed_in):
    run_ = signed_in()
    assert run_.app._on_its_site() is run_.app._on_its_site()
    assert len(run_.context.pages) == 2


def test_a_tab_left_on_documents_is_used_and_left_open(signed_in):
    run_ = signed_in(url=URL)
    assert run_.app._on_its_site() is run_.theirs
    run_.app.close()
    assert run_.context.pages == [run_.theirs]


def test_with_no_rocket_tab_the_run_starts_from_the_front_page(signed_in):
    run_ = signed_in(url="https://elsewhere.example/")
    page = run_.app._on_its_site()
    assert page is not run_.theirs and site.is_documents_url(page.url)
    assert run_.theirs.url == "https://elsewhere.example/"


@pytest.mark.parametrize("home", [
    "", '<a href="/mortgage/servicing/0000000001/payments">Documents</a>',
    '<a href="https://elsewhere.example/mortgage/servicing/1/documents">Documents</a>',
    '<a href="/mortgage/servicing/0000000001/documents">Pay documents</a>',
    # Two loans, and nothing says which one is meant.
    LINK + LINK.replace("0000000001", "0000000002"),
    LINK + '<input type="password">',
])
def test_a_link_that_cannot_be_trusted_is_not_followed(signed_in, home):
    run_ = signed_in(home)
    with pytest.raises(SystemExit):
        run_.app.cmd_discover()
    assert run_.context.pages == [run_.theirs] and run_.theirs.url == HOME
    assert not run_.app.discovery.data


def test_a_new_tab_that_is_not_signed_in_stops_the_run(signed_in):
    run_ = signed_in(documents='<title>Sign in</title><input type="password">')
    with pytest.raises(SystemExit):
        run_.app.cmd_discover()
    assert not run_.app.discovery.data and run_.theirs.url == HOME


def test_the_panel_can_tell_a_finished_sign_in():
    from paperpull_core import signin_watch as watch
    plan = watch.plan_for(site.URLS["login"], site.URLS, site.LOGIN_URL_MARKERS)

    def settles(waiting, url, title):
        return any([waiting.look([{"url": url, "title": title}]) for _ in range(watch.SETTLED_LOOKS)])
    # Neither front page is an account, nor is the sign-in itself.
    waiting = watch.Watch(plan)
    assert not settles(waiting, "https://www.rocket.com/", "Rocket")
    assert not settles(waiting, "https://rocket.com/", "Rocket")
    assert not settles(waiting, "https://auth.rocket.com/login", "Sign in")
    assert settles(waiting, HOME, "Your loan")
