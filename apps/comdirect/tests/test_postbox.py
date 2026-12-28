"""The comdirect PostBox, listed and each document asked for by its own
address (#259).

A made-up PostBox in the shape the tester's recording shows. One table, a
row per document with a title link that opens a new tab, a date, and in
the last cell a menu button whose closed panel holds two links: a
"Download" link to a place on the page itself, and the document's own
address, /id/ and its id, with one query parameter. Nothing is pressed.
Every title, date and id here is invented.

The list is served in Playwright's own Chromium with every name resolved to
nowhere. A document is asked for of a server of the test's own on
127.0.0.1, so nothing reaches the bank, and anything that would ask
context.request in a test without one fails the test.
"""
from io import BytesIO
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sys
import threading
from urllib.parse import parse_qsl, urlsplit
from unittest.mock import Mock

import pytest
from pypdf import PdfWriter

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import storage  # noqa: F401  binds this provider's AppSpec
import comdirect_docs
from paperpull_core import run_reporting, signin_watch
from paperpull_core.models import State
import comdirect_site as site

sync_api = pytest.importorskip("playwright.sync_api")

LIST_URL = site.BASE + "/itx/postboxliste"
IDS = {"one": "ab12" * 8, "two": "cd34" * 8, "three": "ef56" * 8, "four": "a1b2" * 8}
# The recording's shape, three words, /id/ and the id, and one parameter.
PATH = "/itx/postfachakt/dokumentansicht/id/"
QUERY = "?forceDownload=true"

SCRIPT = """<script>
window.clicks = 0;
document.addEventListener('click', () => window.clicks++, true);
</script>"""


def _pdf() -> bytes:
    document = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(document)
    return document.getvalue().ljust(4000, b" ")


PDF = _pdf()


def row(key, *, title=None, date="30.06.2026", unread=False, style="", status="",
        address=None, title_href=None, extra="", title_html=None):
    title = title or "Finanzreport " + key
    address = PATH + IDS[key] + QUERY if address is None else address
    title_href = PATH + IDS[key] if title_href is None else title_href
    return f"""
    <tr class="row{' row--unread' if unread else ''}">
      <td class="mobile" style="display:none"><input type="checkbox" id="m-{key}">31.12.2025</td>
      <td><div><a href="{title_href}" target="_blank" rel="noopener"
        aria-label="Dokument: {title}" style="{style}">{title_html or title}</a></div></td>
      <td>{date}{status}</td>
      <td><span aria-label="Aktionen"><div><div>
        <button type="button" role="combobox" aria-expanded="false" aria-label="Auswahl öffnen"
          id="b-{key}">v</button>
        <div role="dialog" aria-label="Optionen" aria-labelledby="b-{key}">
          <input aria-hidden="true" type="checkbox" id="c-{key}" style="display:none">
          <div id="p-{key}" tabindex="-1" style="display:none">
            <button type="button" aria-label="Schliessen">x</button>
            <div><div>
              <span>Dokument</span>
              <a href="#r-{key}" id="dl-{key}" name="dl" aria-label="Download">Download</a>
              <a href="{address}" id="h-{key}" aria-label="Direkt Download">Direkt Download</a>
              {extra}
            </div></div>
          </div>
        </div>
      </div></div></span></td>
    </tr>"""


# What says the list is whole, as a pager would, unless a test says otherwise.
ONE_PAGE = '<div class="list-info">Seite 1 von 1</div>'


def page_html(*rows, after="", foot="", whole=ONE_PAGE):
    return ('<!doctype html><meta charset="utf-8"><title>PostBox</title>' + SCRIPT +
            '<main><form id="search"><input name="q"></form>'
            '<form id="list" action="/itx/postboxliste" method="post">'
            '<div aria-live="polite"></div><div id="wrap"><div><table class="postbox" id="tbl">'
            '<thead><tr><th></th><th>Betreff</th><th>Datum</th><th></th></tr></thead>'
            '<tbody>' + "".join(rows) + '</tbody>' + foot + '</table></div></div>' + after +
            whole + '</form></main>')


class Served:
    """The made-up list. Every address the browser asks is answered here."""

    def __init__(self, html):
        self.html = html

    def __call__(self, route):
        return route.fulfill(content_type="text/html; charset=utf-8", body=self.html)


@pytest.fixture(autouse=True)
def quick_settle(monkeypatch):
    # A made-up list is drawn at once, so its reads need no long pause.
    monkeypatch.setattr(site, "SETTLE_MS", 20)
    monkeypatch.setattr(site, "STEADY_MS", 40)
    monkeypatch.setattr(site, "SETTLE_LIMIT_MS", 400)
    monkeypatch.setattr(site, "IDLE_MS", 1500)


@pytest.fixture(scope="module")
def playwright():
    with sync_api.sync_playwright() as started:
        yield started


@pytest.fixture(scope="module")
def browser(playwright):
    b = playwright.chromium.launch(args=[
        "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"])
    yield b
    b.close()


@pytest.fixture
def asked(monkeypatch):
    """Every document asked for. In a test with no server of its own, an
    ask is refused before it leaves, so the bank is never asked."""
    calls = []

    def refused(self, url, **kw):
        calls.append(url)
        raise AssertionError("no document is asked for in this test")
    monkeypatch.setattr(sync_api.APIRequestContext, "get", refused)
    return calls


@pytest.fixture
def open_page(browser, asked):
    contexts = []

    def make(served):
        context = browser.new_context()
        page = context.new_page()
        context.route("**/*", served)
        page.goto(LIST_URL)
        contexts.append(context)
        return page
    yield make
    for context in contexts:
        context.close()


def _config(tmp_path, **more):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(dict({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5,
    }, **more)), encoding="utf-8")
    return cfg


def _stops(page, guard, call=None):
    with pytest.raises(site.ListStopped) as stop:
        (call or site.list_documents)(page)
    assert stop.value.guard == guard, stop.value.guard


def _download(page, tmp_path, title="Finanzreport one", date="2026-06-30", document_id=None):
    return site.download_document(page, title, date, tmp_path / "x.pdf",
                                  document_id=IDS["one"] if document_id is None
                                  else document_id)


# -- the list --------------------------------------------------------------------

def test_the_list_reads_each_rows_title_date_and_address_pressing_nothing(open_page):
    page = open_page(Served(page_html(row("one"), row("two", date="01.11.2026"))))
    got = site.list_documents(page)
    assert [(d["title"], d["date"], d["id"], d["address"], d["unread"]) for d in got] == [
        ("Finanzreport one", "2026-06-30", IDS["one"], site.BASE + PATH + IDS["one"] + QUERY,
         False),
        ("Finanzreport two", "2026-11-01", IDS["two"], site.BASE + PATH + IDS["two"] + QUERY,
         False)]
    assert site.is_postbox(page)
    assert page.evaluate("window.clicks") == 0


def test_the_address_is_chosen_by_its_shape_never_by_its_words(open_page):
    # The words are swapped, so the place on the page is "Direkt Download"
    # and the address is "Download". The address is still the one taken.
    html = (row("one").replace('aria-label="Download">Download', 'aria-label="X">Direkt Download')
            .replace('aria-label="Direkt Download">Direkt Download', 'aria-label="Download">Download'))
    page = open_page(Served(page_html(html)))
    assert [d["address"] for d in site.list_documents(page)] == [
        site.BASE + PATH + IDS["one"] + QUERY]


@pytest.mark.parametrize("extra", [
    '<a href="%s%s%s">Download</a>' % (PATH, IDS["one"], QUERY),
    '<a href="https://example.org/id/%s">Download</a>' % IDS["one"],
])
def test_a_row_with_two_document_addresses_stops_the_list(open_page, extra):
    page = open_page(Served(page_html(row("one", extra=extra))))
    _stops(page, "document_address_not_one")


def test_a_row_with_no_document_address_stops_the_list(open_page):
    page = open_page(Served(page_html(row("one", address="#elsewhere"))))
    _stops(page, "document_address_not_one")


@pytest.mark.parametrize("address", [
    "http://kunde.comdirect.de" + PATH + IDS["one"] + QUERY,
    "https://www.comdirect.de" + PATH + IDS["one"] + QUERY,
    "https://kunde.comdirect.de.example.org" + PATH + IDS["one"] + QUERY,
    "https://kunde.comdirect.de:8443" + PATH + IDS["one"] + QUERY,
    "https://u@kunde.comdirect.de" + PATH + IDS["one"] + QUERY,
    PATH + IDS["one"],
    PATH + IDS["one"] + QUERY + "&other=1",
    PATH + IDS["one"] + "?forceDownload=yes1",
    PATH + IDS["one"] + "?inlineView=true",
    PATH + IDS["one"] + QUERY + "#part",
    PATH + IDS["one"][:-1] + QUERY,
    "/itx/postfachakt/dokumentansicht/x/id/" + IDS["one"] + QUERY,
    "/itx/postfach/dokumentansicht/id/" + IDS["one"] + QUERY,
    PATH + IDS["one"] + "/" + QUERY,
])
def test_an_address_of_any_other_shape_stops_the_list_and_nothing_is_asked(
        open_page, asked, tmp_path, address):
    page = open_page(Served(page_html(row("one", address=address))))
    _stops(page, "document_address_refused")
    _stops(page, "document_address_refused", lambda p: _download(p, tmp_path))
    assert asked == []


def test_the_address_check():
    good = site.BASE + PATH + IDS["one"] + QUERY
    assert site.document_address(good) == IDS["one"]
    for bad in (good.replace("https", "http"), good.replace("kunde.", "kunde1."),
                good.replace(".de/", ".de:443/"), good + "&forceDownload=true",
                good.replace("?", "?a=b&"), "https://[broken" + PATH):
        with pytest.raises(site.ListStopped):
            site.document_address(bad)


def test_a_title_link_naming_another_id_stops_the_list(open_page):
    page = open_page(Served(page_html(row("one", title_href=PATH + IDS["two"]))))
    _stops(page, "title_id_not_its_own")


def test_a_title_link_without_an_id_leaves_the_address_as_the_source(open_page):
    page = open_page(Served(page_html(row("one", title_href="/itx/dokument?nr=1"))))
    assert [d["id"] for d in site.list_documents(page)] == [IDS["one"]]


def test_two_rows_with_one_id_stop_the_list(open_page):
    page = open_page(Served(page_html(
        row("one"), row("two", address=PATH + IDS["one"] + QUERY, title_href="/x"))))
    _stops(page, "document_id_shared")


def test_a_title_link_that_cannot_be_read_stops_the_list(open_page):
    page = open_page(Served(page_html(row("one", title_href="https://[broken"))))
    _stops(page, "row_link_unreadable")


# -- unread ----------------------------------------------------------------------------

def test_unread_looking_rows_are_counted_and_left(open_page):
    page = open_page(Served(page_html(row("one", unread=True),
                                      row("two", style="font-weight: 700"), row("three"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport three"]
    assert site.left_aside() == {"unread": 2}


@pytest.mark.parametrize("status", [" <span>Ungelesen</span>", " <b>Neu</b>", " unread",
                                    " <span>new</span>", ' <span aria-label="Ungelesen">●</span>',
                                    ' <img alt="Neu" src="data:,">'])
def test_a_status_written_or_labelled_beside_the_title_makes_a_row_unread(open_page, status):
    page = open_page(Served(page_html(row("one", status=status), row("two"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport two"]


@pytest.mark.parametrize("status, placement", [
    ("<span>PDF</span><span>Neu</span>", "beside"),
    ("<span>Neu</span><span>PDF</span>", "cell"),
    ("<span>PDF</span><span>Neu</span><span>Info</span>", "inside"),
])
def test_an_unread_badge_touching_other_badges_is_left(
        open_page, tmp_path, asked, status, placement):
    if placement == "cell":
        html = row("one", status=" " + status)
    elif placement == "inside":
        html = row("one", title_html="Finanzreport one " + status)
    else:
        html = row("one").replace("</a></div></td>", "</a> " + status + "</div></td>", 1)
    page = open_page(Served(page_html(html, row("two"))))
    assert [d["document_id"] for d in site.collect_documents(page)] == [IDS["two"]]
    assert _download(page, tmp_path) == site.LEFT_UNREAD
    assert asked == []


def test_an_unread_label_on_the_title_is_left_too(open_page):
    html = row("one").replace('aria-label="Dokument: ', 'aria-label="Ungelesen: ')
    page = open_page(Served(page_html(html, row("two"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport two"]


def test_a_title_whose_weight_cannot_be_read_stops_the_list(monkeypatch):
    page = Mock(url=LIST_URL)
    page.locator.return_value.count.return_value = 0
    monkeypatch.setattr(site, "_read_rows", lambda page: {"tables": 1, "strays": 0, "hidden": 0,
        "rows": [{"index": 0, "shown": True, "links": 1, "title": "Finanzreport",
                  "titleHref": PATH + IDS["one"], "dates": ["30.06.2026"], "menus": 1,
                  "marked": False, "weight": None, "addresses": [], "noReferrer": False}]})
    monkeypatch.setattr(site, "_shows_more", lambda page, shown: False)
    monkeypatch.setattr(site, "_whole_signals", lambda page, shown: {"one_page_shown": True})
    _stops(page, "unread_state_unknown")


# -- a list read whole -------------------------------------------------------------------

@pytest.mark.parametrize("after", [
    '<nav aria-label="Seitennavigation"><a href="?p=2">2</a></nav>',
    '<div class="pagination"><a href="?p=2">Weiter</a></div>',
    '<button type="button">Weitere Dokumente laden</button>',
    '<a href="?p=2">Nächste</a>', '<a href="?p=2">»</a>',
    '<a rel="next" href="?p=2" hidden>2</a>',
    '<p>1 - 2 von 23</p>', '<p>1–2 / 45</p>', '<p>2 / 45</p>', '<p>Seite 1 von 3</p>',
    '<p>1 of 23 items</p>', '<p>1 - 2 von 1.234 Dokumenten</p>', '<p>1 - 2 von 2 00</p>',
    '<p>1 - 1 von 2</p>', '<p>1 - 2 / 3</p>', '<h2>45 Dokumente</h2>',
    '<h3>Postfach (3 Dokumente)</h3>', '<p>Sie haben 5 neue Nachrichten</p>',
])
def test_a_postbox_that_may_hold_more_than_its_rows_stops_the_list(open_page, after):
    page = open_page(Served(page_html(row("one"), row("two"), after=after)))
    _stops(page, "further_page_shown")


@pytest.mark.parametrize("foot", [
    '<tfoot><tr><td colspan="4">Seite 1</td></tr></tfoot>',
    '<tfoot><tr><td colspan="4">45 Dokumente</td></tr></tfoot>',
    '<caption>2 Dokumente, 45 insgesamt</caption>',
    '<tfoot><tr><td colspan="4"><button type="button">Weitere Dokumente laden</button>'
    '</td></tr></tfoot>',
])
def test_any_number_in_the_tables_foot_or_caption_but_a_whole_count_stops_the_list(
        open_page, foot):
    page = open_page(Served(page_html(row("one"), row("two"), foot=foot)))
    _stops(page, "further_page_shown")


@pytest.mark.parametrize("count", ["1 - 2 von 2", "1 – 2 / 2", "1 bis 2 von 2 Dokumenten.",
                                   "1 - 2 of 2", "2 Dokumente"])
def test_a_count_of_exactly_the_rows_shown_lets_the_list_be_read(open_page, count):
    for html in (page_html(row("one"), row("two"), after="<p>%s</p>" % count),
                 page_html(row("one"), row("two"),
                           foot='<tfoot><tr><td colspan="4">%s</td></tr></tfoot>' % count)):
        page = open_page(Served(html))
        assert len(site.list_documents(page)) == 2


def test_a_rows_own_title_with_von_and_a_number_is_no_count(open_page):
    page = open_page(Served(page_html(row("one", title="Steuerbescheinigung von 2025"))))
    assert [d["title"] for d in site.collect_documents(page)] == [
        "Steuerbescheinigung von 2025"]


def test_rows_of_another_shape_or_table_or_hidden_stop_the_list(open_page):
    stray = '<tr><td></td><td>Finanzreport ohne Menü</td><td>30.06.2026</td><td></td></tr>'
    _stops(open_page(Served(page_html(row("one"), stray))), "row_shape_unrecognized")
    second = '<table><tbody>' + row("two") + '</tbody></table>'
    _stops(open_page(Served(page_html(row("one"), after=second))), "rows_in_more_than_one_table")
    hidden = row("two").replace("<tr ", '<tr style="display: none" ', 1)
    _stops(open_page(Served(page_html(row("one"), hidden))), "hidden_row_present")


@pytest.mark.parametrize("date", ["", "30.06.26", "30.06.2026 bis 01.07.2026", "31.02.2026"])
def test_a_row_without_one_date_stops_the_list(open_page, date):
    page = open_page(Served(page_html(row("one"), row("two", date=date))))
    _stops(page, "unrecognized_date")


def test_a_page_with_no_rows_or_off_the_site_stops(open_page):
    page = open_page(Served(page_html()))
    _stops(page, "no_visible_rows")
    page.goto("https://www.example.org/itx/postboxliste")
    _stops(page, "postbox_not_signed_in")
    assert not site.is_postbox(page)


# -- the document, asked for by its address ----------------------------------------------

class _Site(BaseHTTPRequestHandler):
    def do_GET(self):
        server = self.server
        parts = urlsplit(self.path)
        server.asked.append((parts.path, self.headers.get("Referer")))
        status, headers, body = server.answers.get(parts.path, (None, None, None))
        if status is None:
            if "/id/" in parts.path:
                status, headers, body = 200, {"Content-Type": "application/pdf"}, PDF
            else:
                status, headers, body = (200, {"Content-Type": "text/html; charset=utf-8"},
                                         server.html.encode("utf-8"))
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        if "Content-Length" not in headers:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def local_browser(playwright):
    """Every name resolved to nowhere but the two servers' own addresses."""
    b = playwright.chromium.launch(args=[
        "--disable-background-networking",
        "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE 127.0.0.2"])
    yield b
    b.close()


@pytest.fixture
def servers(local_browser, monkeypatch):
    """The PostBox at 127.0.0.1 and another host at 127.0.0.2, each a server
    of the test's own. The address check is the app's own, with the
    server's address in place of kunde.comdirect.de."""
    made = []
    for host in ("127.0.0.1", "127.0.0.2"):
        httpd = ThreadingHTTPServer((host, 0), _Site)
        httpd.asked, httpd.answers, httpd.html = [], {}, ""
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        made.append(httpd)
    own, other = made
    port = own.server_address[1]
    real = site.document_address

    def here(url):
        return (urlsplit(url or "").scheme == "http" and urlsplit(url).hostname == "127.0.0.1"
                and urlsplit(url).port == port)
    monkeypatch.setattr(site, "is_safe_url", here)

    def local(href):
        parts = urlsplit(href)
        if not here(href):
            raise site.ListStopped("x", guard="document_address_refused")
        return real(site.BASE + parts.path + ("?" + parts.query if parts.query else "")
                    + ("#" + parts.fragment if parts.fragment else ""))
    monkeypatch.setattr(site, "document_address", local)
    context = local_browser.new_context()
    page = context.new_page()

    def start(html):
        own.html = html
        page.goto("http://127.0.0.1:%d/itx/postboxliste" % port)
        return page
    yield start, own, other
    context.close()
    for httpd in made:
        httpd.shutdown()
        httpd.server_close()


def _asked_ids(server):
    return [re.search(r"/id/(\w+)", path).group(1) for path, _ in server.asked if "/id/" in path]


def test_a_document_is_asked_for_once_at_its_address_and_saved(servers, tmp_path):
    start, own, other = servers
    page = start(page_html(row("one"), row("two")))
    assert _download(page, tmp_path) is True
    assert (tmp_path / "x.pdf").read_bytes() == PDF
    assert _asked_ids(own) == [IDS["one"]]
    # No Referer of the app's own making.
    assert [ref for path, ref in own.asked if "/id/" in path] == [None]
    assert page.evaluate("window.clicks") == 0


@pytest.mark.parametrize("status, headers, body, guard", [
    (302, {"Location": "OTHER"}, b"", "download_redirected"),
    (301, {"Location": "/itx/anmelden"}, b"", "download_redirected"),
    (307, {"Location": PATH + IDS["two"] + QUERY}, b"", "download_redirected"),
    (403, {"Content-Type": "text/html"}, b"<p>Nein</p>", "download_refused"),
    (401, {}, b"", "download_refused"),
    (200, {"Content-Type": "text/html; charset=utf-8"}, b"<form><input type=password>",
     "download_was_a_page"),
    (200, {"Content-Type": "application/octet-stream"}, PDF, "download_not_a_pdf"),
    (200, {"Content-Type": "application/pdf"}, b"<html>" + PDF, "download_not_a_pdf"),
])
def test_an_answer_that_is_not_the_pdf_stops_the_run_and_nothing_is_saved(
        servers, tmp_path, status, headers, body, guard):
    start, own, other = servers
    there = "http://127.0.0.2:%d%s%s" % (other.server_address[1], PATH, IDS["one"])
    headers = {k: (there if v == "OTHER" else v) for k, v in headers.items()}
    own.answers[PATH + IDS["one"]] = (status, headers, body)
    page = start(page_html(row("one")))
    _stops(page, guard, lambda p: _download(p, tmp_path))
    assert _asked_ids(own) == [IDS["one"]] and other.asked == []
    assert list(tmp_path.iterdir()) == []


def test_an_answer_larger_than_a_document_is_refused_by_its_length(servers, tmp_path,
                                                                    monkeypatch):
    start, own, other = servers
    monkeypatch.setattr(site.intake, "DOCUMENT_BYTES", len(PDF) - 1)
    page = start(page_html(row("one")))
    _stops(page, "download_too_large", lambda p: _download(p, tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_a_file_already_there_is_never_written_over_and_nothing_is_asked(servers, tmp_path):
    start, own, other = servers
    (tmp_path / "x.pdf").write_bytes(b"sentinel")
    page = start(page_html(row("one")))
    _stops(page, "file_already_there", lambda p: _download(p, tmp_path))
    assert (tmp_path / "x.pdf").read_bytes() == b"sentinel"
    assert _asked_ids(own) == []


def test_a_document_recorded_without_its_id_or_changed_is_never_asked(servers, tmp_path):
    start, own, other = servers
    page = start(page_html(row("one")))
    _stops(page, "document_id_not_recorded", lambda p: _download(p, tmp_path, document_id=""))
    _stops(page, "document_changed", lambda p: _download(p, tmp_path, title="Kontoauszug"))
    assert _download(page, tmp_path, document_id=IDS["two"]) == site.NOT_LISTED
    assert _asked_ids(own) == []


def test_a_run_saves_each_read_row_once_and_a_replaced_one_again(servers, tmp_path,
                                                                 monkeypatch):
    start, own, other = servers
    page = start(page_html(row("one"), row("two", unread=True),
                           row("three", title="Jahressteuerbescheinigung 2025",
                               date="15.02.2026")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    arguments = ["--config", str(_config(tmp_path)), "--all", "--yes"]
    assert comdirect_docs.main(arguments) == 0
    assert comdirect_docs.main(arguments) == 0
    assert sorted(_asked_ids(own)) == sorted([IDS["one"], IDS["three"]])
    saved = sorted(p.relative_to(tmp_path / "out").as_posix()
                   for p in (tmp_path / "out").rglob("*.pdf"))
    assert saved == ["Kontoauszuege/2026-06-30 comdirect Finanzreport.pdf",
                     "Steuerbescheinigungen/2026-02-15 comdirect Jahressteuerbescheinigung.pdf"]
    # comdirect replaces the statement, the same title and date, another id.
    page = start(page_html(row("four", title="Finanzreport one")))
    assert comdirect_docs.main(arguments) == 0
    assert _asked_ids(own)[-1] == IDS["four"]
    assert len(list((tmp_path / "out").rglob("*Finanzreport*.pdf"))) == 2
    assert page.evaluate("window.clicks") == 0


# -- what a run and Diagnose write ----------------------------------------------------------

def test_a_stop_names_its_guard_and_nothing_of_the_page(open_page, tmp_path, monkeypatch):
    page = open_page(Served(page_html(row("one", title="Zorvex Finanzreport",
                                          title_href=PATH + IDS["two"]))))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    with pytest.raises(comdirect_docs.listing.ListNotRead):
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--all", "--yes"])
    (path,) = (tmp_path / "out").rglob("failure-all-*.json")
    payload = path.read_text(encoding="utf-8")
    report = json.loads(payload)
    assert report["step"] == "read the documents list"
    assert report["extra"] == {"title_id_not_its_own": True}
    for word in ("Zorvex", IDS["one"], IDS["two"], "30.06.2026"):
        assert word not in payload, word


def test_a_refused_document_names_its_guard_in_the_failure_file(servers, tmp_path,
                                                                monkeypatch):
    start, own, other = servers
    own.answers[PATH + IDS["one"]] = (403, {}, b"")
    page = start(page_html(row("one")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    with pytest.raises(comdirect_docs.listing.ListNotRead):
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--all", "--yes"])
    (path,) = (tmp_path / "out").rglob("failure-all-*.json")
    assert json.loads(path.read_text(encoding="utf-8"))["extra"] == {"download_refused": True}


def test_diagnose_writes_the_postbox_as_counts_only(open_page, tmp_path, monkeypatch):
    page = open_page(Served(page_html(
        row("one"), row("two", unread=True), row("three", title_href="/x"),
        row("four", extra='<a href="%s%s%s">x</a>' % (PATH, IDS["four"], QUERY)))))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": [], "mapped": True})
    assert comdirect_docs.main(["--config", str(_config(tmp_path)), "--diagnose"]) == 0
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(
        encoding="utf-8")
    info = json.loads(written)
    assert info["postbox"] == {
        "rows": 4, "tables": 1, "other_rows": 0, "with_title": 4, "with_one_date": 4,
        "with_id_in_title": 3, "with_one_menu": 4, "with_menu_panel": 4,
        "with_safe_link_words": 3, "with_expected_query_key": 3,
        "with_document_address": 3, "address_id_matches_title_id": 2,
        "with_two_or_more_addresses": 1, "unread": 1, "further_page_shown": False,
        "search_filled": False, "dialog_shown": False, "table_says_more_rows": False,
        "full_count_shown": False, "one_page_shown": True}
    assert info["collect_guard"] == {"document_address_not_one": True}
    for word in ("Finanzreport", IDS["one"], "30.06.2026", "forceDownload"):
        assert word not in written, word
    assert page.evaluate("window.clicks") == 0


def test_diagnose_with_two_postbox_tabs_still_writes_its_file_and_survey(
        open_page, tmp_path, monkeypatch):
    def two_tabs(self):
        raise site.ListStopped("Leave only one comdirect PostBox tab open.",
                               guard="multiple_postbox_tabs")
    monkeypatch.setattr(comdirect_docs.App, "page", two_tabs)
    assert comdirect_docs.main(["--config", str(_config(tmp_path)), "--diagnose"]) == 0
    diagnostics = tmp_path / "out" / "Diagnostics"
    info = json.loads((diagnostics / "diagnose-documents.json").read_text(encoding="utf-8"))
    assert info["stopped"]["facts"] == {"multiple_postbox_tabs": True}
    (survey,) = diagnostics.glob("survey-diagnose-*.json")
    assert "multiple_postbox_tabs" in survey.read_text(encoding="utf-8")


def test_a_list_that_cannot_be_read_again_stops_the_run(open_page, tmp_path, monkeypatch):
    """A list read again for a document that the browser cannot answer
    stops the run, and the document is never marked failed."""
    page = open_page(Served(page_html(row("one"))))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    own = site._read_rows
    calls = []

    def read(p):
        calls.append(1)
        if len(calls) > 3:
            raise RuntimeError("Target page, context or browser has been closed")
        return own(p)
    monkeypatch.setattr(site, "_read_rows", read)
    with pytest.raises(comdirect_docs.listing.ListNotRead):
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--all", "--yes"])
    (path,) = (tmp_path / "out").rglob("failure-all-*.json")
    assert json.loads(path.read_text(encoding="utf-8"))["extra"] == {"rows_unreadable": True}
    progress = tmp_path / "out" / "progress.json"
    records = json.loads(progress.read_text(encoding="utf-8")) if progress.exists() else {}
    assert not [r for r in records.values() if r.get("state") == "Failed"]


def _guards():
    found = set()
    for name in ("comdirect_site.py", "comdirect_docs.py"):
        text = (APP / name).read_text(encoding="utf-8")
        found |= set(re.findall(r'guard(?:: str)? ?= ?"([a-z_]+)"', text))
        found |= set(re.findall(r'_stop\([^)]*?"([a-z_]+)"\)', text, re.S))
    return sorted(found)


def test_every_guard_is_found():
    guards = _guards()
    assert {"guard_not_named", "multiple_postbox_tabs", "document_address_refused",
            "download_refused", "file_already_there"} <= set(guards)


@pytest.mark.parametrize("guard", _guards() + [
    "with_id_in_title", "with_document_address", "address_id_matches_title_id",
    "with_two_or_more_addresses", "with_menu_panel", "search_filled", "with_safe_link_words",
    "with_expected_query_key", "dialog_shown", "table_says_more_rows", "full_count_shown",
    "one_page_shown"])
def test_every_guard_reaches_the_failure_file_as_written(guard):
    # A key the failure file's word filter does not know is written with its
    # letters hidden, and then names no check at all (#294).
    from paperpull_core import failure, words
    kept = words.shape_tree(failure._only_safe({guard: True}), words.words_for("comdirect"))
    assert kept == {guard: True}


# -- the review of 8a11ceea ------------------------------------------------------------

def test_a_badge_beside_the_title_in_its_own_cell_makes_a_row_unread(open_page):
    html = row("one").replace('</a></div></td>', '</a> <span class="badge">Neu</span></div></td>', 1)
    assert "badge" in html
    page = open_page(Served(page_html(html, row("two"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport two"]


@pytest.mark.parametrize("around", ['<div aria-disabled="true">', '<div hidden>',
                                    '<div inert>', '<fieldset disabled>'])
def test_an_address_the_page_turned_off_stops_the_list(open_page, around, asked):
    link = '<a href="%s%s%s" id="h-one"' % (PATH, IDS["one"], QUERY)
    close = "</fieldset>" if "fieldset" in around else "</div>"
    html = row("one").replace(link, around + link, 1).replace(
        'Direkt Download</a>', 'Direkt Download</a>' + close, 1)
    assert around in html
    page = open_page(Served(page_html(html)))
    _stops(page, "document_address_turned_off")
    assert asked == []


@pytest.mark.parametrize("query", ["?orderDownload=true", "?printDownload=true"])
def test_a_query_key_other_than_the_one_taken_stops_a_single_row(open_page, asked, query):
    page = open_page(Served(page_html(row("one", address=PATH + IDS["one"] + query))))
    _stops(page, "document_address_refused")
    assert asked == []


@pytest.mark.parametrize("elsewhere", [False, True])
def test_the_sign_in_page_counts_only_where_it_ends_on_the_site(servers, monkeypatch,
                                                               elsewhere):
    # The browser follows the sign-in's own redirect, as for a person, and
    # where it ended is what is checked, so a tab that left is never taken.
    start, own, other = servers
    port = own.server_address[1]
    there = ("http://127.0.0.2:%d/start" % other.server_address[1] if elsewhere
             else "http://127.0.0.1:%d/start" % port)
    own.answers["/lp/wt/login"] = (302, {"Location": there}, b"")
    monkeypatch.setitem(site.URLS, "login", "http://127.0.0.1:%d/lp/wt/login" % port)
    page = start(page_html(row("one")))
    assert site.open_sign_in(page) is (not elsewhere)


def test_diagnose_reads_no_postbox_once_the_tab_left_the_site(open_page, tmp_path,
                                                              monkeypatch):
    page = open_page(Served(page_html(row("one"))))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)

    def moved(p, dwell_ms=0):
        p.goto("https://www.example.org/elsewhere")
        return {"pages": [{"on_site": False}], "mapped": True}
    monkeypatch.setattr(site, "survey", moved)
    monkeypatch.setattr(site, "_read_rows", lambda p: pytest.fail("read off the site"))
    # The tab left while Diagnose was reading it, so nothing it read is
    # kept, the file says the tab was not read and why, and the report ends
    # as one that read nothing (#453).
    with pytest.raises(SystemExit) as ended:
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--diagnose"])
    assert ended.value.code == run_reporting.NOTHING_READ
    info = json.loads((tmp_path / "out" / "Diagnostics" / "diagnose-documents.json")
                      .read_text(encoding="utf-8"))
    assert "postbox" not in info and "survey" not in info
    assert info["tab_not_read"] is True
    assert info["why"] == "the tab was not at an address this app reads"


def test_documents_in_another_order_or_retitled_keep_their_one_record(servers, tmp_path,
                                                                      monkeypatch):
    start, own, other = servers
    pages = {}
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: pages["now"])
    cfg = str(_config(tmp_path))
    pages["now"] = start(page_html(row("one", title="Kontoauszug"),
                                   row("two", title="Kontoauszug"), row("three")))
    assert comdirect_docs.main(["--config", cfg, "--discover"]) == 0
    assert comdirect_docs.main(["--config", cfg, "--pilot", "--max-docs", "2"]) == 0
    assert len(_asked_ids(own)) == 2
    # Shown in the other order, and the third with a corrected title.
    pages["now"] = start(page_html(row("three", title="Finanzreport korrigiert"),
                                   row("two", title="Kontoauszug"),
                                   row("one", title="Kontoauszug")))
    assert comdirect_docs.main(["--config", cfg, "--all", "--yes"]) == 0
    assert sorted(_asked_ids(own)) == sorted(IDS[k] for k in ("one", "two", "three"))
    records = json.loads(next((tmp_path / "out").rglob("discovery*.json"))
                         .read_text(encoding="utf-8"))
    titles = sorted(r["title"] for r in records.values() if isinstance(r, dict))
    assert titles == ["Finanzreport korrigiert", "Kontoauszug", "Kontoauszug"]


@pytest.mark.parametrize("answer", ["no", None])
def test_a_full_run_without_yes_asks_and_takes_nothing_unless_told_yes(servers, tmp_path,
                                                                       monkeypatch, answer):
    start, own, other = servers
    page = start(page_html(row("one")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)

    def asked(prompt):
        if answer is None:
            raise EOFError
        return answer
    monkeypatch.setattr("builtins.input", asked)
    if answer is None:
        # No console to answer it, which stops the run.
        with pytest.raises(SystemExit) as left:
            comdirect_docs.main(["--config", str(_config(tmp_path)), "--all"])
        assert left.value.code == 3
    else:
        assert comdirect_docs.main(["--config", str(_config(tmp_path)), "--all"]) == 0
    assert _asked_ids(own) == []


@pytest.fixture
def two_postbox_tabs(browser, monkeypatch):
    context = browser.new_context()
    context.route("**/*", Served(page_html(row("one"))))
    for _ in range(2):
        context.new_page().goto(LIST_URL)

    def attached(self):
        self._cdp_mode = True
        return context
    monkeypatch.setattr(comdirect_docs.App, "browser", attached)
    yield
    context.close()


@pytest.mark.parametrize("command", ["--login", "--record"])
def test_login_and_record_with_two_postbox_tabs_say_so_and_stop(two_postbox_tabs, tmp_path,
                                                                capsys, command):
    with pytest.raises(SystemExit) as stopped:
        comdirect_docs.main(["--config", str(_config(tmp_path)), command])
    assert stopped.value.code == 2
    assert "Leave only one comdirect PostBox tab open." in capsys.readouterr().out


def test_diagnose_with_two_real_postbox_tabs_writes_its_guard(two_postbox_tabs, tmp_path):
    assert comdirect_docs.main(["--config", str(_config(tmp_path)), "--diagnose"]) == 0
    diagnostics = tmp_path / "out" / "Diagnostics"
    info = json.loads((diagnostics / "diagnose-documents.json").read_text(encoding="utf-8"))
    assert info["stopped"]["facts"] == {"multiple_postbox_tabs": True}


# -- the review of 43cc4ebe ---------------------------------------------------------------

@pytest.mark.parametrize("off", ["disabled", 'aria-disabled="true"', "hidden", "inert"])
def test_a_row_menu_the_page_turned_off_stops_the_list(open_page, asked, off):
    html = row("one").replace('role="combobox"', 'role="combobox" ' + off, 1)
    page = open_page(Served(page_html(html)))
    _stops(page, "document_address_turned_off")
    assert asked == []


def test_an_unread_word_in_the_title_link_makes_a_row_unread(open_page):
    page = open_page(Served(page_html(
        row("one", title_html='Finanzreport one <span class="tag">Neu</span>'),
        row("two", title="Neue Kontoinformation"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Neue Kontoinformation"]


@pytest.mark.parametrize("after", ["<h2>Dokumente (45)</h2>", "<h2>Dokumente: 45</h2>",
                                   "<p>(45)</p>", "<p>Postfach 45</p>"])
def test_any_number_around_the_list_but_its_own_count_stops_it(open_page, after):
    page = open_page(Served(page_html(row("one"), row("two"), after=after)))
    _stops(page, "further_page_shown")


@pytest.mark.parametrize("after", ["<h2>Dokumente (2)</h2>", "<p>Seite 1 von 1</p>"])
def test_a_count_after_its_word_or_a_one_page_pager_lets_the_list_be_read(open_page, after):
    page = open_page(Served(page_html(row("one"), row("two"), after=after)))
    assert len(site.list_documents(page)) == 2


@pytest.mark.parametrize("after", ['<div aria-busy="true"></div>',
                                   '<div class="loading-spinner">…</div>'])
def test_a_list_still_loading_stops(open_page, after):
    page = open_page(Served(page_html(row("one"), after=after)))
    _stops(page, "list_still_loading")


def _as_run(monkeypatch):
    for name, value in (("SETTLE_MS", 500), ("STEADY_MS", 2500), ("SETTLE_LIMIT_MS", 12000)):
        monkeypatch.setattr(site, name, value)


def test_rows_drawn_two_seconds_late_are_waited_for(open_page, monkeypatch):
    _as_run(monkeypatch)
    late = json.dumps(row("two") + row("three"))
    html = page_html(row("one"), after="<script>setTimeout(() => document.querySelector("
                     "'tbody').insertAdjacentHTML('beforeend', %s), 2000)</script>" % late)
    page = open_page(Served(html))
    assert [d["id"] for d in site.list_documents(page)] == [IDS[k] for k in ("one", "two", "three")]


KIND_TITLES = {
    "Kreditkartenabrechnung": "Kreditkartenabrechnung", "Depotauszug": "Depotauszug",
    "Wertpapierabrechnung Kauf": "Wertpapierabrechnung Kauf",
    "Wertpapierabrechnung Verkauf": "Wertpapierabrechnung Verkauf",
    "Wertpapierabrechnung": "Wertpapierabrechnung", "Ertragsabrechnung": "Ertragsabrechnung",
    "Kapitalmassnahme": "Kapitalmaßnahme", "Sparplanabrechnung": "Sparplanabrechnung",
    "Kosteninformation": "Kosteninformation", "Vertragsinformation": "Sonderbedingungen",
    "Preis- und Leistungsverzeichnis": "Preis- und Leistungsverzeichnis",
    "Vollmacht": "Vollmacht",
    "Informationsbogen Einlagensicherung": "Informationsbogen Einlagensicherung",
    "Mitteilung": "Mitteilung",
}


def test_every_kind_has_a_title_here():
    assert sorted(KIND_TITLES) == sorted(comdirect_docs.KINDS)


@pytest.mark.parametrize("summary", sorted(comdirect_docs.KINDS))
def test_each_kind_is_discovered_with_only_its_own_category_wanted(open_page, tmp_path,
                                                                   monkeypatch, summary):
    kind = comdirect_docs.KINDS[summary]
    page = open_page(Served(page_html(row("one", title=KIND_TITLES[summary]))))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = _config(tmp_path, document_types=[kind])
    assert comdirect_docs.main(["--config", str(cfg), "--discover"]) == 0
    records = json.loads(next((tmp_path / "out").rglob("discovery*.json"))
                         .read_text(encoding="utf-8"))
    found = [r for r in records.values() if isinstance(r, dict) and r.get("title")]
    assert [(r["summary"], r["category"]) for r in found] == [(summary, kind)]


def test_a_row_unread_when_its_turn_comes_is_marked_left_neither_done_nor_failed(servers, tmp_path,
                                                                                 monkeypatch):
    start, own, other = servers
    pages = {"now": start(page_html(row("one")))}
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: pages["now"])
    cfg = str(_config(tmp_path))
    assert comdirect_docs.main(["--config", cfg, "--discover"]) == 0
    pages["now"] = start(page_html(row("one", unread=True)))
    assert comdirect_docs.main(["--config", cfg, "--resume", "--yes"]) == 0
    assert _asked_ids(own) == []
    records = json.loads((tmp_path / "out" / "progress.json").read_text(encoding="utf-8"))
    [record] = [r for r in records.values() if isinstance(r, dict) and "left_unread" in r]
    assert record["left_unread"] is True
    assert record["state"] not in (State.FAILED.value, State.COMPLETED.value, State.PDF_SAVED.value)
    assert not record.get("downloaded_ok")


def test_a_pilot_passes_a_document_left_unread_until_a_discovery_lists_it_read(
        servers, tmp_path, monkeypatch):
    """The newest document, discovered and unsaved, turns unread. A Pilot of
    one leaves it, marked, and the next Pilot takes the older one in its
    place. Once it is shown as read and listed again, it is taken (review
    of 04075345)."""
    start, own, other = servers
    newer = row("one", date="30.06.2026")
    older = row("two", date="31.05.2026")
    pages = {"now": start(page_html(newer, older))}
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: pages["now"])
    cfg = str(_config(tmp_path, pilot_count=1))
    assert comdirect_docs.main(["--config", cfg, "--discover"]) == 0
    # Shown as unread now, so its turn finds it so, and nothing is asked.
    pages["now"] = start(page_html(row("one", date="30.06.2026", unread=True), older))
    assert comdirect_docs.main(["--config", cfg, "--pilot"]) == 0
    assert _asked_ids(own) == []
    # The next Pilot passes it and takes the older one.
    assert comdirect_docs.main(["--config", cfg, "--pilot"]) == 0
    assert _asked_ids(own) == [IDS["two"]]
    # Read now, so a discovery lists it, and it is taken.
    pages["now"] = start(page_html(newer, older))
    assert comdirect_docs.main(["--config", cfg, "--pilot"]) == 0
    assert _asked_ids(own) == [IDS["two"], IDS["one"]]


def test_a_document_the_bank_cannot_give_now_fails_alone_and_resume_takes_it(
        servers, tmp_path, monkeypatch):
    start, own, other = servers
    own.answers[PATH + IDS["one"]] = (503, {"Content-Type": "text/plain"}, b"busy")
    page = start(page_html(row("one"), row("two")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = str(_config(tmp_path))
    assert comdirect_docs.main(["--config", cfg, "--all", "--yes"]) == 1
    assert sorted(_asked_ids(own)) == sorted([IDS["one"], IDS["two"]])
    del own.answers[PATH + IDS["one"]]
    assert comdirect_docs.main(["--config", cfg, "--resume", "--yes"]) == 0
    assert _asked_ids(own)[-1] == IDS["one"]
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 2


@pytest.mark.parametrize("max_docs", ["0", "-1"])
def test_a_pilot_takes_no_more_than_its_count_whatever_max_docs_says(servers, tmp_path,
                                                                      monkeypatch, max_docs):
    start, own, other = servers
    page = start(page_html(row("one"), row("two", date="01.07.2026"),
                           row("three", date="02.07.2026")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = str(_config(tmp_path, pilot_count=1))
    assert comdirect_docs.main(["--config", cfg, "--pilot", "--max-docs", max_docs]) == 0
    assert len(_asked_ids(own)) == 1


def test_diagnose_counts_only_the_kinds_discover_would_list(open_page, tmp_path, monkeypatch):
    page = open_page(Served(page_html(row("one"))))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": [], "mapped": True})
    cfg = _config(tmp_path, document_types=[comdirect_docs.doc_types.TAX])
    assert comdirect_docs.main(["--config", str(cfg), "--diagnose"]) == 0
    info = json.loads((tmp_path / "out" / "Diagnostics" / "diagnose-documents.json")
                      .read_text(encoding="utf-8"))
    assert info["collected"] == 0 and info["postbox"]["rows"] == 1


# -- the review of 8f4ae0ba ---------------------------------------------------------------

class ServedWithAnswers(Served):
    """The list, and a background answer of comdirect's own, JSON keyed and
    valued by a joint holder's name."""

    def __call__(self, route):
        if "/api/" in route.request.url:
            return route.fulfill(content_type="application/json",
                                 body=json.dumps({"April May": {"name": "April May", "n": 1}}))
        return super().__call__(route)


def test_diagnose_writes_no_name_from_the_page_in_any_file(browser, tmp_path, monkeypatch):
    """A joint holder's name, not the configured owner's, in the page's
    title, a heading, a row's title and the keys and values of a background
    answer the page keeps asking for. "April" and "May" are words on the
    fixed list, so only writing no text of the page keeps them out. The tab
    is found and listened to by the app's own page(), as in a run."""
    html = page_html(row("one", title="April May Finanzreport"),
                     after="<h1>April May</h1><h2>Postfach von April May</h2>"
                           "<script>setInterval(() => fetch('/api/postfach'), 50)</script>")
    context = browser.new_context()
    context.route("**/*", ServedWithAnswers(
        html.replace("<title>PostBox</title>", "<title>April May</title>")))
    context.new_page().goto(LIST_URL)

    def attached(self):
        self._cdp_mode = True
        return context
    monkeypatch.setattr(comdirect_docs.App, "browser", attached)
    try:
        assert comdirect_docs.main(["--config", str(_config(tmp_path)), "--diagnose"]) == 0
    finally:
        context.close()
    written = [p for p in (tmp_path / "out").rglob("*") if p.is_file()]
    (survey,) = [p for p in written if p.name.startswith("survey-diagnose-")]
    for path in written:
        data = path.read_bytes()
        assert b"April" not in data and b"May" not in data, path.name
    # The listener heard the background answers, and kept only their count.
    calls = json.loads(survey.read_text(encoding="utf-8"))["requests"]
    assert calls["counts"]["provider"] > 0 and calls["seen"] == []
    info = json.loads((tmp_path / "out" / "Diagnostics" / "diagnose-documents.json")
                      .read_text(encoding="utf-8"))
    (summary,) = info["survey"]["pages"]
    assert summary["on_site"] is True and summary["headings"] == 2
    assert {type(v) for v in summary.values()} <= {bool, int}


def test_an_attachment_in_another_cell_is_never_the_document(open_page, asked):
    attachment = ' <a href="%s%s%s">Anhang</a>' % (PATH, IDS["two"], QUERY)
    page = open_page(Served(page_html(row("one", status=attachment))))
    assert [d["address"] for d in site.list_documents(page)] == [
        site.BASE + PATH + IDS["one"] + QUERY]
    page = open_page(Served(page_html(row("one", address="#nothing", status=attachment))))
    _stops(page, "document_address_not_one")
    assert asked == []


@pytest.mark.parametrize("change", [
    # The button has no id, so no dialog can be its panel.
    lambda html: html.replace('id="b-one">v</button>', '>v</button>'),
    # The dialog names another button.
    lambda html: html.replace('aria-labelledby="b-one"', 'aria-labelledby="b-other"'),
    # The panel is no dialog.
    lambda html: html.replace('<div role="dialog" aria-label="Optionen"', '<div aria-label="Optionen"'),
    # Two dialogs say they are its panel.
    lambda html: html.replace('<div role="dialog" aria-label="Optionen" aria-labelledby="b-one">',
                              '<div role="dialog" aria-labelledby="b-one"></div>'
                              '<div role="dialog" aria-label="Optionen" aria-labelledby="b-one">'),
])
def test_a_menu_button_with_no_one_panel_of_its_row_stops_the_list(open_page, asked, change):
    html = change(row("one"))
    assert html != row("one")
    page = open_page(Served(page_html(html)))
    _stops(page, "menu_panel_not_found")
    assert asked == []


@pytest.mark.parametrize("inside", ['<img alt="Ungelesen" src="data:,">',
                                    '<span aria-label="neu"></span>',
                                    '<i title="Unread"></i>'])
def test_an_unread_mark_inside_the_title_link_makes_a_row_unread(open_page, inside):
    page = open_page(Served(page_html(row("one", title_html="Finanzreport one " + inside),
                                      row("two"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport two"]


@pytest.mark.parametrize("action", ['<button type="button" class="mark-unread">●</button>',
                                    '<button type="button" aria-label="Als ungelesen markieren">'
                                    '●</button>'])
@pytest.mark.parametrize("panel_style", ["display:none", "display:block"])
def test_a_mark_unread_action_in_the_menu_panel_leaves_a_row_read(open_page, panel_style, action):
    html = row("one", extra=action).replace(
        'id="p-one" tabindex="-1" style="display:none"',
        'id="p-one" tabindex="-1" style="%s"' % panel_style)
    page = open_page(Served(page_html(html)))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport one"]


def test_a_hidden_unread_class_leaves_a_row_read_and_a_shown_one_does_not(open_page):
    hidden = '<span class="unread" style="display:none"></span>'
    page = open_page(Served(page_html(row("one", status=hidden))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport one"]
    page = open_page(Served(page_html(row("one", status='<span class="unread">●</span>'))))
    assert site.collect_documents(page) == []


def test_a_list_that_changes_its_rows_but_not_their_number_is_read_once_settled(
        open_page, monkeypatch):
    _as_run(monkeypatch)
    later = json.dumps(row("two"))
    html = page_html(row("one"), after="<script>setTimeout(() => document.querySelector("
                     "'tbody').innerHTML = %s, 1500)</script>" % later)
    page = open_page(Served(html))
    assert [d["id"] for d in site.list_documents(page)] == [IDS["two"]]


@pytest.mark.parametrize("field", ['<input name="q" value="Steuer">',
                                   '<input type="search" name="q" value="2025">',
                                   '<input type="date" name="from" value="2026-01-01">',
                                   '<textarea name="q">Depot</textarea>'])
def test_a_search_or_filter_filled_in_stops_the_list(open_page, field):
    page = open_page(Served(page_html(row("one"), row("two")).replace('<input name="q">', field)))
    _stops(page, "list_filtered")


def test_a_search_typed_after_the_page_loaded_stops_the_list(open_page):
    page = open_page(Served(page_html(row("one"))))
    assert len(site.list_documents(page)) == 1
    page.evaluate("document.querySelector('input[name=q]').value = 'Steuer'")
    _stops(page, "list_filtered")


@pytest.mark.parametrize("back", ['<a href="?p=1">Vorherige Seite</a>', '<a href="?p=1">Zurück</a>',
                                  '<button type="button">Previous</button>',
                                  '<a href="?p=1">prev</a>', '<a href="?p=1">«</a>',
                                  '<button type="button">‹</button>',
                                  '<a rel="prev" href="?p=1" hidden>1</a>'])
def test_a_way_back_to_an_earlier_page_stops_the_list_unless_it_is_the_one_page(open_page, back):
    _stops(open_page(Served(page_html(row("one"), row("two"), after=back, whole=""))),
           "further_page_shown")
    # Only a count read whole in the table's caption or foot excuses it,
    # never one beside it (review of 00f6071d).
    for count in ("<p>Seite 1 von 1</p>", "<p>1 - 2 von 2</p>"):
        _stops(open_page(Served(page_html(row("one"), row("two"), after=back, whole=count))),
               "further_page_shown")
    for foot in ('<tfoot><tr><td colspan="4">1 - 2 von 2</td></tr></tfoot>',
                 '<caption>Dokumente 1–2 von 2</caption>'):
        page = open_page(Served(page_html(row("one"), row("two"), after=back, whole="",
                                          foot=foot)))
        assert len(site.list_documents(page)) == 2


def test_a_tab_closed_between_two_reads_of_the_list_stops_the_run(open_page, tmp_path,
                                                                   monkeypatch):
    page = open_page(Served(page_html(row("one"))))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    process = comdirect_docs.App.process
    waits = page.wait_for_timeout

    def closed(ms):
        raise RuntimeError("Target page, context or browser has been closed")

    def downloading(self, docs, dry_run=False):
        # The list was read whole, and the tab closes as its documents are
        # asked for.
        page.wait_for_timeout = closed
        try:
            return process(self, docs, dry_run)
        finally:
            page.wait_for_timeout = waits
    monkeypatch.setattr(comdirect_docs.App, "process", downloading)
    with pytest.raises(comdirect_docs.listing.ListNotRead):
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--all", "--yes"])
    (path,) = (tmp_path / "out").rglob("failure-all-*.json")
    assert json.loads(path.read_text(encoding="utf-8"))["extra"] == {"rows_unreadable": True}
    progress = tmp_path / "out" / "progress.json"
    records = json.loads(progress.read_text(encoding="utf-8")) if progress.exists() else {}
    assert not [r for r in records.values() if r.get("state") == "Failed"]


def _discovered(tmp_path):
    records = json.loads(next((tmp_path / "out").rglob("discovery*.json"))
                         .read_text(encoding="utf-8"))
    return [r for r in records.values() if isinstance(r, dict) and r.get("title")]


def test_a_title_of_a_kind_this_app_keeps_no_folder_for_is_an_other_document(
        open_page, tmp_path, monkeypatch):
    page = open_page(Served(page_html(row("one", title="Police für mein Auto"))))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    assert comdirect_docs.main(["--config", str(_config(tmp_path)), "--discover"]) == 0
    assert [r["category"] for r in _discovered(tmp_path)] == [comdirect_docs.OTHER]


def test_a_pilot_count_of_none_is_unset_and_max_docs_still_holds(servers, tmp_path,
                                                                   monkeypatch):
    start, own, other = servers
    page = start(page_html(row("one"), row("two", date="01.07.2026"),
                           row("three", date="02.07.2026")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = str(_config(tmp_path, pilot_count=0))
    assert comdirect_docs.main(["--config", cfg, "--pilot", "--max-docs", "1"]) == 0
    assert _asked_ids(own) == [IDS["three"]]


@pytest.mark.parametrize("count", [0, None])
def test_a_pilot_with_no_count_takes_one(servers, tmp_path, monkeypatch, count):
    start, own, other = servers
    page = start(page_html(row("one"), row("two", date="01.07.2026"),
                           row("three", date="02.07.2026")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = _config(tmp_path, pilot_count=count)
    assert comdirect_docs.main(["--config", str(cfg), "--pilot"]) == 0
    assert _asked_ids(own) == [IDS["three"]]


def test_a_document_no_longer_listed_is_passed_and_a_pilot_moves_on(servers, tmp_path,
                                                                      monkeypatch):
    start, own, other = servers
    pages = {"now": start(page_html(row("one")))}
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: pages["now"])
    cfg = str(_config(tmp_path, pilot_count=1))
    assert comdirect_docs.main(["--config", cfg, "--discover"]) == 0
    # comdirect replaces it, the same title and date under another id.
    pages["now"] = start(page_html(row("four", title="Finanzreport one")))
    assert comdirect_docs.main(["--config", cfg, "--pilot"]) == 0
    assert _asked_ids(own) == [IDS["four"]]
    states = {r["document_id"]: r["state"] for r in _discovered(tmp_path)}
    assert states == {IDS["one"]: "No Longer Listed", IDS["four"]: "Completed"}
    assert not list((tmp_path / "out").rglob("failure-*.json"))
    # The next Pilot is not held on it either.
    assert comdirect_docs.main(["--config", cfg, "--pilot"]) == 0
    assert _asked_ids(own) == [IDS["four"]]


def test_a_rate_limit_stops_the_run_and_fails_no_document(servers, tmp_path, monkeypatch):
    start, own, other = servers
    for key in ("one", "two"):
        own.answers[PATH + IDS[key]] = (429, {"Retry-After": "600"}, b"")
    page = start(page_html(row("one"), row("two")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    with pytest.raises(comdirect_docs.listing.ListNotRead):
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--all", "--yes"])
    assert len(_asked_ids(own)) == 1
    (path,) = (tmp_path / "out").rglob("failure-all-*.json")
    assert json.loads(path.read_text(encoding="utf-8"))["extra"] == {"download_rate_limit": True}
    progress = tmp_path / "out" / "progress.json"
    records = json.loads(progress.read_text(encoding="utf-8")) if progress.exists() else {}
    assert not [r for r in records.values() if r.get("state") == "Failed"]


TEN = {"r%d" % i: ("%02d" % i) * 16 for i in range(10)}


def test_a_count_of_ten_rows_after_its_word_lets_ten_rows_be_read(open_page):
    IDS.update(TEN)
    try:
        rows = [row(key) for key in TEN]
        page = open_page(Served(page_html(*rows, after="<p>Dokumente 1–10 von 10</p>")))
        assert len(site.list_documents(page)) == 10
    finally:
        for key in TEN:
            del IDS[key]


def test_a_run_saves_through_delivery_as_it_is_signed(servers, tmp_path, monkeypatch):
    from paperpull_core import testkit
    strict = testkit.StrictDelivery().install(monkeypatch)
    start, own, other = servers
    page = start(page_html(row("one")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    assert comdirect_docs.main(["--config", str(_config(tmp_path)), "--all", "--yes"]) == 0
    assert [call.name for call in strict.calls] == ["place"]
    assert strict.calls[0].arguments["data"] == PDF
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1


# -- the review of 2907d960 ---------------------------------------------------------------

@pytest.mark.parametrize("after", ["", "<p>2 Dokumente</p>", "<h2>Dokumente (2)</h2>",
                                   "<p>Seite 1</p>"])
def test_a_list_that_shows_nothing_saying_it_is_whole_stops(open_page, after):
    page = open_page(Served(page_html(row("one"), row("two"), after=after, whole="")))
    _stops(page, "list_not_shown_whole" if "Seite" not in after else "further_page_shown")


@pytest.mark.parametrize("whole", ["<p>1 - 2 von 2</p>", "<p>Dokumente 1–2 von 2</p>",
                                   "<p>Seite 1 von 1</p>"])
def test_a_whole_count_or_a_one_page_pager_lets_the_list_be_read(open_page, whole):
    page = open_page(Served(page_html(row("one"), row("two"), whole=whole)))
    assert len(site.list_documents(page)) == 2


def test_a_discover_of_a_list_not_shown_whole_records_nothing(open_page, tmp_path,
                                                               monkeypatch):
    page = open_page(Served(page_html(row("one"), whole="")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    with pytest.raises(comdirect_docs.listing.ListNotRead):
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--discover"])
    (path,) = (tmp_path / "out").rglob("failure-*.json")
    assert json.loads(path.read_text(encoding="utf-8"))["extra"] == {"list_not_shown_whole": True}
    found = list((tmp_path / "out").rglob("discovery*.json"))
    assert not found or not [r for r in json.loads(found[0].read_text(encoding="utf-8")).values()
                             if isinstance(r, dict) and r.get("title")]


@pytest.mark.parametrize("after, guard", [
    ('<button type="button">Weitere Kontoauszüge anzeigen</button>', "further_page_shown"),
    ('<a href="?all=1">Ältere Dokumente aus 2024 laden</a>', "further_page_shown"),
])
def test_a_control_for_more_stops_the_list_even_beside_a_one_page_pager(open_page, after, guard):
    _stops(open_page(Served(page_html(row("one"), row("two"), after=after))), guard)


def test_a_table_that_counts_more_rows_than_it_holds_stops_the_list(open_page):
    html = page_html(row("one")).replace('<table class="postbox"', '<table aria-rowcount="40" '
                                         'class="postbox"')
    _stops(open_page(Served(html)), "table_says_more_rows")
    html = page_html(row("one")).replace('<table class="postbox"', '<table aria-rowcount="2" '
                                         'class="postbox"')
    assert len(site.list_documents(open_page(Served(html)))) == 1


@pytest.mark.parametrize("query", [QUERY, "?orderDownload=true"])
def test_a_document_link_that_says_it_orders_a_copy_stops_and_nothing_is_asked(
        open_page, asked, query):
    html = row("one", address=PATH + IDS["one"] + query).replace(
        'aria-label="Direkt Download">Direkt Download',
        'aria-label="Kostenpflichtige Kopie bestellen">Kostenpflichtige Kopie bestellen')
    page = open_page(Served(page_html(html)))
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard in ("document_link_not_safe", "document_address_refused")
    if query == QUERY:
        assert stop.value.guard == "document_link_not_safe"
    assert asked == []


@pytest.mark.parametrize("title", ["", "Kopie per Post bestellen"])
def test_a_document_link_whose_title_is_forbidden_stops_the_list(open_page, title):
    html = row("one").replace('aria-label="Direkt Download">',
                              'aria-label="Direkt Download" title="%s">' % title)
    page = open_page(Served(page_html(html)))
    if title:
        _stops(page, "document_link_not_safe")
    else:
        assert len(site.list_documents(page)) == 1


# Every read of a field's value is counted in the page, so a test can say a
# field was never read.
TRAP = """<script>
window.reads = 0;
for (const el of document.querySelectorAll('[data-trap]')) {
  const real = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
  Object.defineProperty(el, 'value', {get() { window.reads++; return real.get.call(this); },
                                      set(v) { real.set.call(this, v); }});
}
</script>"""


@pytest.mark.parametrize("field", [
    '<input data-trap autocomplete="one-time-code" name="q" value="123456">',
    '<input data-trap type="password" name="pin" value="secret">',
    '<input data-trap autocomplete="username" name="search" value="someone">',
    '<input data-trap type="text" name="code" value="123456">',
])
def test_a_field_that_may_hold_a_code_or_a_name_is_never_read(open_page, field):
    page = open_page(Served(page_html(row("one"), after=field + TRAP)))
    if 'type="password"' in field:
        # A password field is a sign-in page, read no further.
        _stops(page, "postbox_not_signed_in")
        _stops(page, "postbox_not_signed_in", site.postbox_facts)
    else:
        assert len(site.list_documents(page)) == 1
        site.postbox_facts(page)
    assert page.evaluate("window.reads") == 0


def test_a_dialog_shown_over_the_list_stops_it_and_its_field_is_never_read(open_page):
    dialog = ('<div role="dialog" aria-modal="true" aria-label="Sicherheitsabfrage"><input data-trap '
              'autocomplete="one-time-code" name="q" value="123456"></div>')
    page = open_page(Served(page_html(row("one"), after=dialog + TRAP)))
    ready = site.RUN_READY
    rows = page.locator(ready["selector"])
    assert rows.count() == 1
    assert rows.evaluate_all(signin_watch._COUNT_CLEAR_ROWS_JS, ready["dialog_selectors"]) == 0
    _stops(page, "dialog_shown")
    assert page.evaluate("window.reads") == 0
    # A dialog not shown, as every row's own panel is, is no stop.
    hidden = dialog.replace('<div role="dialog"', '<div role="dialog" style="display:none"')
    page = open_page(Served(page_html(row("one"), after=hidden)))
    rows = page.locator(ready["selector"])
    assert rows.evaluate_all(signin_watch._COUNT_CLEAR_ROWS_JS, ready["dialog_selectors"]) == 1
    assert len(site.list_documents(page)) == 1


@pytest.mark.parametrize("field, filtered", [
    ('<select name="art"><option>Alle</option><option selected>Kontoauszüge</option></select>',
     True),
    ('<select name="art"><option>Alle</option><option>Kontoauszüge</option></select>', False),
    ('<select name="art"><option>Kontoauszüge</option><option selected>Alle</option></select>',
     False),
    ('<label><input type="checkbox" name="ungelesen" checked> Nur ungelesene</label>', True),
    ('<label><input type="checkbox" name="ungelesen"> Nur ungelesene</label>', False),
])
def test_a_filter_chosen_or_ticked_stops_the_list(open_page, field, filtered):
    page = open_page(Served(page_html(row("one"), after=field)))
    if filtered:
        _stops(page, "list_filtered")
    else:
        assert len(site.list_documents(page)) == 1


@pytest.mark.parametrize("status", [" <span>Ungelesene Nachricht</span>", " ungelesenen",
                                    " <span>Unread message</span>",
                                    ' <span aria-label="Nachricht ungelesene"></span>'])
def test_an_unread_word_in_any_german_or_english_form_makes_a_row_unread(open_page, status):
    page = open_page(Served(page_html(row("one", status=status), row("two"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport two"]


def test_a_pilot_passes_documents_already_saved_before_counting(servers, tmp_path,
                                                                monkeypatch):
    start, own, other = servers
    pages = {"now": start(page_html(row("one")))}
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: pages["now"])
    cfg = str(_config(tmp_path, pilot_count=1))
    assert comdirect_docs.main(["--config", cfg, "--pilot"]) == 0
    assert _asked_ids(own) == [IDS["one"]]
    # comdirect replaces it, the same title and date under another id, and
    # the saved one is still listed beside it.
    pages["now"] = start(page_html(row("one"), row("four", title="Finanzreport one")))
    assert comdirect_docs.main(["--config", cfg, "--pilot"]) == 0
    assert _asked_ids(own) == [IDS["one"], IDS["four"]]


def test_a_row_turned_unread_with_a_badge_in_its_title_is_left_not_stopped(servers, tmp_path):
    start, own, other = servers
    page = start(page_html(row("one", title_html='Finanzreport one <span>Neu</span>')))
    assert _download(page, tmp_path) == site.LEFT_UNREAD
    assert _asked_ids(own) == []


# -- the review of db3c6d9e ---------------------------------------------------------------

@pytest.mark.parametrize("words", ["Kostenpflichtig herunterladen", "Download (Gebühr 5 EUR)",
                                   "Gebührenpflichtiger Download", "Download, fee applies",
                                   "Download (charge applies)"])
def test_a_document_link_that_says_it_costs_stops_the_list(open_page, asked, words):
    html = row("one").replace('aria-label="Direkt Download">Direkt Download',
                              'aria-label="%s">%s' % (words, words))
    _stops(open_page(Served(page_html(html))), "document_link_not_safe")
    assert asked == []


@pytest.mark.parametrize("status", [" Nicht gelesen", " <span>noch nicht gelesen</span>",
                                    " not read", ' <span title="Not yet read">●</span>'])
def test_not_read_in_any_words_makes_a_row_unread(open_page, status):
    page = open_page(Served(page_html(row("one", status=status), row("two"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport two"]


def test_a_one_page_pager_of_another_widget_says_nothing_of_the_postbox(open_page):
    html = page_html(row("one"), whole="").replace(
        "</main>", '</main><aside><h3>Nachrichten</h3><p>Seite 1 von 1</p></aside>')
    _stops(open_page(Served(html)), "list_not_shown_whole")


@pytest.mark.parametrize("field, filtered", [
    ('<select name="art"><option selected>Kontoauszüge</option><option>Alle</option></select>',
     True),
    ('<select name="art"><option>Kontoauszüge</option><option>Alle</option></select>', True),
    ('<select name="art"><option>Alle Dokumente</option><option>Kontoauszüge</option></select>',
     False),
    ('<select name="art"><option>Steuer</option><option selected>All</option></select>', False),
])
def test_a_list_box_is_no_filter_only_when_it_says_all(open_page, field, filtered):
    page = open_page(Served(page_html(row("one"), after=field)))
    if filtered:
        _stops(page, "list_filtered")
    else:
        assert len(site.list_documents(page)) == 1


def test_a_page_whose_requests_never_settle_stops_the_list(browser, asked):
    context = browser.new_context()
    try:
        html = page_html(row("one"), after="<script>setInterval(() => fetch('/api/x'), 100)"
                                           "</script>")
        context.route("**/*", ServedWithAnswers(html))
        page = context.new_page()
        page.goto(LIST_URL, wait_until="domcontentloaded")
        _stops(page, "network_not_idle")
    finally:
        context.close()


@pytest.mark.parametrize("dialog", [
    '<div role="alertdialog" aria-label="Freigabe"><p>Bitte in der App freigeben</p></div>',
    '<div role="dialog"><input data-trap autocomplete="one-time-code" value="123456"></div>',
    '<dialog id="prompt"><p>Sitzung</p></dialog><script>'
    'document.getElementById("prompt").showModal()</script>',
    '<div role="dialog" style="position:fixed;right:0;bottom:0">Hinweis</div>',
    '<div role="dialog" style="position:absolute;left:0;top:25vh;width:100vw;height:50vh">Hinweis</div>',
])
def test_a_blocking_dialog_stops_the_list_unread(open_page, dialog):
    html = page_html(row("one")).replace("</main>", "</main>" + dialog + TRAP)
    page = open_page(Served(html))
    _stops(page, "dialog_shown")
    assert page.evaluate("window.reads") == 0


def test_a_pilot_of_one_passes_a_saved_newest_document_to_the_next(servers, tmp_path,
                                                                   monkeypatch):
    start, own, other = servers
    pages = {"now": start(page_html(row("one", date="02.07.2026")))}
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: pages["now"])
    cfg = str(_config(tmp_path))
    assert comdirect_docs.main(["--config", cfg, "--pilot", "--max-docs", "1"]) == 0
    assert _asked_ids(own) == [IDS["one"]]
    pages["now"] = start(page_html(row("one", date="02.07.2026"), row("two", date="01.07.2026")))
    assert comdirect_docs.main(["--config", cfg, "--pilot", "--max-docs", "1"]) == 0
    assert _asked_ids(own) == [IDS["one"], IDS["two"]]


@pytest.mark.parametrize("pager, whole", [
    ('<nav class="pagination">Seite 1 von 1</nav>', True),
    ('<div class="pager"> Seite 1 von 1 </div>', True),
    ('<nav class="pagination">Seite 1 von 1 <a href="?p=2">2</a></nav>', False),
    ('<nav class="pagination"><button type="button">Seite 1 von 1</button></nav>', False),
])
def test_a_pager_that_only_says_it_is_the_one_page_lets_the_list_be_read(open_page, pager,
                                                                          whole):
    page = open_page(Served(page_html(row("one"), whole=pager)))
    if whole:
        assert len(site.list_documents(page)) == 1
    else:
        _stops(page, "further_page_shown")


# -- the review of 04075345 ---------------------------------------------------------------

def _link_says(words, more="", extra=""):
    return row("one", extra=extra).replace('aria-label="Direkt Download">Direkt Download',
                              'aria-label="Direkt Download" %s>%s' % (more, words))


@pytest.mark.parametrize("html", [
    _link_says("Download für 5,00 €"),
    _link_says("Download 2.50"),
    _link_says("Download (EUR)"),
    _link_says("Direkt Download", 'aria-describedby="fee-one"', '<p id="fee-one">5,00 €</p>'),
    _link_says("Direkt Download", 'aria-describedby="fee-one"', '<p id="fee-one">Entgelt</p>'),
    _link_says("Direkt Download", 'aria-labelledby="fee-one"',
               '<p id="fee-one">Download kostenpflichtig</p>'),
    _link_says("Nachdruck herunterladen"),
    _link_says("Ersatz Download"),
    _link_says("Entgeltpflichtiger Download"),
    _link_says("Zweitschrift Download"),
    _link_says("Download für 5 Euro"),
    _link_says("Herunterladen (5,-)"),
    _link_says("Download 5.-"),
    _link_says("Download", 'aria-labelledby="say-one"',
               '<p id="say-one">Enroll in electronic delivery</p>'),
    _link_says("Download", 'aria-labelledby="say-one"', '<p id="say-one">Save settings</p>'),
    _link_says("Download", 'aria-describedby="say-one"', '<p id="say-one">Save settings</p>'),
])
def test_a_price_or_a_fee_said_on_or_beside_a_document_link_stops_the_list(open_page, asked, html):
    _stops(open_page(Served(page_html(html))), "document_link_not_safe")
    assert asked == []


def test_a_document_link_described_by_plain_words_is_taken(open_page):
    html = _link_says("Direkt Download", 'aria-describedby="what-one"', '<p id="what-one">PDF</p>')
    assert len(site.list_documents(open_page(Served(page_html(html))))) == 1


def test_a_shown_status_button_that_says_unread_makes_a_row_unread(open_page):
    """Read, and never pressed (review of 04075345)."""
    status = ' <button type="button" aria-label="Ungelesen"><img alt=""></button>'
    page = open_page(Served(page_html(row("one", status=status), row("two"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport two"]
    assert page.evaluate("window.clicks") == 0


def test_a_hidden_unread_label_leaves_a_row_read(open_page):
    status = ' <span aria-label="Ungelesen" style="display:none"></span>'
    page = open_page(Served(page_html(row("one", status=status), row("two"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport one",
                                                                  "Finanzreport two"]


def test_a_one_page_pager_of_a_widget_in_the_same_main_says_nothing_of_the_postbox(open_page):
    html = page_html(row("one"), whole="").replace(
        "</main>", '<section><h3>Nachrichten</h3><p>Seite 1 von 1</p></section></main>')
    _stops(open_page(Served(html)), "list_not_shown_whole")
    page = open_page(Served(html))
    facts = site.postbox_facts(page)
    assert facts["one_page_shown"] is False and facts["full_count_shown"] is False


@pytest.mark.parametrize("count, whole", [("8–10 von 10", False), ("1–10 von 10", True)])
def test_a_range_says_the_list_is_whole_only_from_its_first_row(open_page, monkeypatch, count,
                                                               whole):
    keys = ["k%d" % n for n in range(10)]
    for n, key in enumerate(keys):
        monkeypatch.setitem(IDS, key, "%02d" % n + "ab" * 15)
    html = page_html(*[row(key) for key in keys], whole='<p>Dokumente %s</p>' % count)
    page = open_page(Served(html))
    if whole:
        assert len(site.list_documents(page)) == 10
    else:
        _stops(page, "further_page_shown")
        assert site.postbox_facts(open_page(Served(html)))["full_count_shown"] is False


@pytest.mark.parametrize("field, filtered", [
    ('<select name="art"><option selected>Alle ungelesenen Dokumente</option>'
     '<option>Alle</option></select>', True),
    ('<select name="art"><option selected>Alle Dokumente</option></select>', False),
    ('<label><input type="radio" name="art" checked> Nur Kontoauszüge</label>'
     '<label><input type="radio" name="art"> Alle</label>', True),
    ('<label><input type="radio" name="art"> Nur Kontoauszüge</label>'
     '<label><input type="radio" name="art" checked> Alle</label>', False),
])
def test_a_filter_is_none_only_on_an_exact_all_choice(open_page, field, filtered):
    page = open_page(Served(page_html(row("one"), after=field)))
    if filtered:
        _stops(page, "list_filtered")
    else:
        assert len(site.list_documents(page)) == 1


def test_a_refresh_still_out_after_the_page_first_settled_stops_the_list(browser, asked):
    """The page was idle once, and then asks again, and its answer never
    comes while the old rows still show (review of 04075345)."""
    context = browser.new_context()
    try:
        html = page_html(row("one"), after="<script>window.refresh = () => "
                                           "fetch('/api/postfach/neu')</script>")
        served = Served(html)

        def held(route):
            if "/api/" in route.request.url:
                return  # never answered
            return served(route)
        context.route("**/*", held)
        page = context.new_page()
        page.goto(LIST_URL)
        page.wait_for_load_state("networkidle")
        site.watch_requests(page)
        page.evaluate("setTimeout(window.refresh, 0)")
        _stops(page, "network_not_idle")
    finally:
        context.close()


DIALOG_TRAP = """<script>
window.reads = 0;
for (const el of document.querySelectorAll('[data-dialog-trap]')) {
  const walk = [el].concat(Array.from(el.querySelectorAll('*')));
  for (const node of walk) {
    for (const name of ['textContent', 'innerText', 'outerHTML', 'innerHTML']) {
      const proto = name === 'innerText' ? HTMLElement.prototype
        : name === 'textContent' ? Node.prototype : Element.prototype;
      const real = Object.getOwnPropertyDescriptor(proto, name);
      Object.defineProperty(node, name, {get() { window.reads++; return real.get.call(this); }});
    }
    for (const text of Array.from(node.childNodes).filter(n => n.nodeType === 3))
      for (const name of ['data', 'nodeValue', 'textContent', 'wholeText']) {
        const proto = name === 'textContent' ? Node.prototype
          : name === 'nodeValue' ? Node.prototype
          : name === 'wholeText' ? Text.prototype : CharacterData.prototype;
        const real = Object.getOwnPropertyDescriptor(proto, name);
        Object.defineProperty(text, name, {get() { window.reads++; return real.get.call(this); }});
      }
  }
}
</script>"""


@pytest.mark.parametrize("call", ["list", "facts"])
def test_a_dialogs_words_are_never_read(open_page, call):
    dialog = ('<div role="dialog" aria-modal="true" data-dialog-trap aria-label="Freigabe"><p>Zahl 47 am '
              '01.07.2026</p><p>Seite 1 von 1</p></div>')
    page = open_page(Served(page_html(row("one")).replace("</main>", "</main>" + dialog
                                                           + DIALOG_TRAP)))
    if call == "list":
        _stops(page, "dialog_shown")
    else:
        assert site.postbox_facts(page) == {"dialog_shown": True}
    assert page.evaluate("window.reads") == 0


def test_a_dialog_stop_says_what_kind_of_dialog_by_counts_alone(open_page):
    # The PostBox's rows show and a dialog that is no row's panel does too
    # (#259). The stop says how many there are and how they are laid out,
    # and reads no word of them and no field.
    notice = ('<div role="dialog" data-dialog-trap aria-label="Hinweis" '
              'style="position:fixed;top:0;left:0;width:100vw;height:100vh">'
              '<p>Zahl 47</p><input value="123456"><button>Ok</button></div>')
    inner = ('<div role="dialog" data-dialog-trap><p>Info</p><a href="/x">mehr</a></div>')
    page = open_page(Served(page_html(row("one"), after=inner).replace(
        "</main>", "</main>" + notice + DIALOG_TRAP)))
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "dialog_shown"
    facts = stop.value.facts
    assert facts["dialogs"] == 3 and facts["dialogs_shown"] == 3
    assert facts["other"] == 2 and facts["other_in_a_row"] == 0
    assert facts["other_in_main"] == 1 and facts["other_beside_main"] == 1
    assert facts["other_fixed"] == 1 and facts["other_over_the_window"] == 1
    assert facts["other_over_the_list"] == 1
    assert facts["other_with_a_field"] == 1 and facts["other_with_a_button"] == 1
    assert facts["other_with_a_link"] == 1 and facts["other_unnamed"] == 1
    assert facts["other_modal"] == 0 and facts["other_alert"] == 0
    assert all(type(v) is int for v in facts.values())
    assert page.evaluate("window.reads") == 0


def test_a_dialog_stop_is_written_with_every_count_readable_and_no_word_of_the_dialog(
        open_page, tmp_path, monkeypatch):
    notice = ('<div role="dialog" data-dialog-trap aria-label="Zorvexquill Hinweis" '
              'style="position:fixed;top:0;left:0;width:100vw;height:100vh">'
              '<p>Zahl 4711</p><input value="123456"><button>Quintessenz</button></div>')
    inner = ('<div role="dialog" data-dialog-trap><p>Info</p><a href="/x/Vexilla">mehr</a></div>')
    page = open_page(Served(page_html(row("one"), after=inner).replace(
        "</main>", "</main>" + notice + DIALOG_TRAP)))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    with pytest.raises(comdirect_docs.listing.ListNotRead):
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--discover"])
    (path,) = (tmp_path / "out").rglob("failure-*.json")
    text = path.read_text(encoding="utf-8")
    assert json.loads(text)["extra"] == {
        "dialog_shown": True, "dialogs": 3, "dialogs_shown": 3, "other": 2,
        "other_in_a_row": 0, "other_in_header": 0, "other_in_main": 1, "other_beside_main": 1,
        "other_alert": 0, "other_modal": 0, "other_fixed": 1, "other_over_the_window": 1,
        "other_over_the_list": 1,
        "other_with_a_field": 1, "other_with_a_button": 1, "other_with_a_link": 1,
        "other_unnamed": 1}
    for private in ("zorvexquill", "4711", "123456", "quintessenz", "vexilla", "hinweis"):
        assert private not in text.lower(), private


def test_a_key_or_number_the_page_adds_to_the_dialog_counts_never_reaches_the_file(
        open_page, tmp_path, monkeypatch):
    """Only the app's own keys are read, each bounded. A page that adds a key
    of its own, or makes a count absurd, is left out as written to the file."""
    monkeypatch.setattr(site, "_DIALOG_FACTS_JS",
                        "(sel) => Object.assign((%s)(sel), {code: 47123, extra_47123: 7, "
                        "dialogs_shown: 4711000})" % site._DIALOG_FACTS_JS)
    notice = '<div role="dialog" aria-modal="true" data-dialog-trap aria-label="Hinweis"><p>Info</p></div>'
    page = open_page(Served(page_html(row("one")).replace("</main>", "</main>" + notice + DIALOG_TRAP)))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    with pytest.raises(comdirect_docs.listing.ListNotRead):
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--discover"])
    (path,) = (tmp_path / "out").rglob("failure-*.json")
    text = path.read_text(encoding="utf-8")
    extra = json.loads(text)["extra"]
    assert extra["dialogs"] == 2 and extra["dialogs_shown"] == 1000 and "code" not in extra
    assert not [k for k in extra if "47123" in k or k.startswith("extra")]
    assert "47123" not in text and "4711000" not in text


def test_the_dialog_counts_are_empty_off_the_site(open_page):
    page = open_page(Served(page_html(row("one"))))
    counted = site.dialog_facts(page)
    assert counted["dialogs"] == 1 and counted["other"] == 0
    page.goto("about:blank")
    assert site.dialog_facts(page) == {}


def test_diagnose_reads_nothing_of_a_page_showing_a_dialog(browser, tmp_path, monkeypatch, asked):
    dialog = '<div role="dialog" aria-modal="true" data-dialog-trap><p>Zahl 47</p></div>'
    context = browser.new_context()
    try:
        context.route("**/*", Served(page_html(row("one")).replace(
            "</main>", "</main>" + dialog + DIALOG_TRAP)))
        page = context.new_page()
        page.goto(LIST_URL)
        monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
        monkeypatch.setattr(site, "detect_security_challenge",
                            lambda p: pytest.fail("the page's words were read"))
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--diagnose"])
        assert page.evaluate("window.reads") == 0
        report = json.loads(next((tmp_path / "out").rglob("diagnose-documents.json"))
                            .read_text(encoding="utf-8"))
        assert report["stopped"]["facts"] == {"dialog_shown": True}
        assert "postbox" not in report and "survey" not in report
    finally:
        context.close()


def test_diagnose_keeps_only_the_challenge_marker_from_the_page(open_page, tmp_path, monkeypatch):
    help_panel = ('<aside role="dialog"><p>Hilfe zur photoTAN-App</p>'
                  '<p>Private example. Try again later.</p></aside>')
    html = page_html(row("one")).replace("</main>", "</main>" + help_panel)
    page = open_page(Served(html))
    assert site.dialog_block(page) is None
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    monkeypatch.setattr(sync_api.Locator, "inner_text",
                        lambda *a, **k: pytest.fail("rendered text was fetched"))
    assert comdirect_docs.main(["--config", str(_config(tmp_path)), "--diagnose"]) == 0
    report = json.loads(next((tmp_path / "out").rglob("diagnose-documents.json"))
                        .read_text(encoding="utf-8"))
    assert report["challenge"] == comdirect_docs.shape_tree(
        "Possible rate limiting detected: 'try again later'",
        comdirect_docs.words_for("comdirect", site))
    assert report["collected"] == 1


START_PAGE = ('<!doctype html><title>Start</title><main><h1>Willkommen</h1>'
              '<a href="/lp/home">Konto</a></main>'
              '<div role="dialog" aria-label="Hinweis"><p>Neu bei uns</p>'
              '<button>Schliessen</button></div>')


EMPTY_WITH_NOTICE = page_html() .replace("</main>", '<div role="dialog" aria-label="Hinweis">'
                                         '<p>Neu bei uns</p></div></main>')
HIDDEN_TABLE_WITH_NOTICE = page_html(row("one")).replace(
    '<div id="wrap">', '<div id="wrap" style="display:none">').replace(
    "</main>", '<div role="dialog" aria-label="Hinweis"><p>Neu</p></div></main>')
COUNTS = {"on_postbox_address": 0, "tables_shown": 0, "table_rows_shown": 0,
          "row_links_shown": 0, "row_menus_shown": 0, "dialogs_shown": 1, "document_rows_hidden": 0}


@pytest.mark.parametrize("html", [START_PAGE, EMPTY_WITH_NOTICE, HIDDEN_TABLE_WITH_NOTICE])
def test_no_list_with_a_notice_says_only_what_is_known(open_page, html):
    """A start page, an empty PostBox and a notice hiding the table look the
    same, so the stop does not say which page it is (#259)."""
    page = open_page(Served(html))
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "no_list_with_notice"
    assert str(stop.value) == site.NO_LIST_WORDS
    words = str(stop.value)
    # Told to open the PostBox and answer the TAN comdirect asks for there, which
    # comes midway, and a notice is only something to close by hand (#259).
    assert "open the PostBox yourself" in words and "TAN" in words
    assert "close it yourself" in words and "probably not open yet" in words
    assert stop.value.facts["dialogs_shown"] == 1
    assert "Neu bei uns" not in json.dumps(stop.value.facts)


def test_the_start_page_counts_are_counts_of_nothing_in_a_list(open_page):
    page = open_page(Served(START_PAGE))
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.facts == COUNTS


class Hop:
    """A tab that is off comdirect's site from its Nth read of its address."""

    def __init__(self, page, off_from):
        self._page, self._reads, self._off = page, 0, off_from

    @property
    def url(self):
        self._reads += 1
        return "https://www.example.org/x" if self._reads >= self._off else self._page.url

    def __getattr__(self, name):
        return getattr(self._page, name)


@pytest.mark.parametrize("off_from", [1, 2, 3, 4, 5])
def test_a_tab_that_leaves_comdirect_gives_no_counts(open_page, off_from):
    # Five reads of the address on the way, one for each check and each side of
    # the two counts. A move at any of them keeps nothing of the destination.
    page = Hop(open_page(Served(START_PAGE)), off_from)
    got = site.dialog_block(page)
    assert got is None or got[2] == {}, (off_from, got)
    # Nothing is said of the page when it moved before the rows were counted.
    assert got is None or got[0] == ("dialog_shown" if off_from <= 3 else "no_list_with_notice")


def test_a_tab_that_stays_gives_the_counts(open_page):
    got = site.dialog_block(Hop(open_page(Served(START_PAGE)), 99))
    assert got == ("no_list_with_notice", site.NO_LIST_WORDS, COUNTS)


def test_the_counts_made_off_the_site_are_not_kept(open_page):
    page = open_page(Served(START_PAGE))
    page.goto("https://www.example.org/x")
    assert site.shape_facts(page) == {}
    assert site._rows_shown(page) is True


def test_a_stop_with_no_rows_says_whether_the_tab_is_at_the_postbox_address(open_page):
    # The address the tester gave, a fixed path and nothing else of the page, so
    # a failure file says which page a run began on (#259).
    page = open_page(Served(START_PAGE))
    assert site.shape_facts(page)["on_postbox_address"] == 0
    page.goto(site.BASE + "/itx/posteingangsuche?execution=e1s1")
    assert site.shape_facts(page)["on_postbox_address"] == 1
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "no_list_with_notice" and stop.value.facts["on_postbox_address"] == 1
    # Already at the PostBox, so it is not told to open it or to enter a TAN to get there.
    assert str(stop.value) == site.OPEN_NO_LIST_WORDS
    assert "probably not open" not in str(stop.value) and "open the PostBox" not in str(stop.value)
    assert "finished loading" in str(stop.value) and "TAN" in str(stop.value)
    assert "execution" not in json.dumps(stop.value.facts)
    page.goto(site.BASE + "/itx/posteingangsuche.html")
    assert site.shape_facts(page)["on_postbox_address"] == 0


def test_a_start_page_with_many_unshown_and_shown_dialog_layers_is_not_a_list(open_page):
    """The tester's failure page held 16 dialog elements, 15 of them rendered,
    two tables of 8 rows, 3 title-like links and 1 menu button, and no row
    that is a document. None of that is the PostBox, and nothing is pressed
    or read from it (#259)."""
    layers = "".join('<div role="dialog" aria-label="L%d"><p>x</p></div>' % n for n in range(15))
    start = ('<!doctype html><title>Start</title><main><h1>Willkommen</h1>'
             '<table><tr><td>Konto</td></tr><tr><td>Depot</td></tr></table>'
             '<table><tr><td>a</td></tr><tr><td>b</td></tr></table>'
             '<a href="/x" target="_blank" aria-label="Eins">Eins</a></main>' + layers + SCRIPT)
    page = open_page(Served(start))
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "no_list_with_notice"
    assert stop.value.facts["tables_shown"] == 2 and stop.value.facts["dialogs_shown"] == 15
    assert page.evaluate("window.clicks") == 0


def test_a_page_with_no_rows_names_what_shape_it_shows(open_page):
    page = open_page(Served('<!doctype html><main><table><tr><td>a</td></tr></table></main>'))
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "no_visible_rows"
    assert "open the PostBox yourself" in str(stop.value) and "TAN" in str(stop.value)
    assert stop.value.facts["tables_shown"] == 1 and stop.value.facts["table_rows_shown"] == 1


def test_diagnose_stops_with_no_list_and_a_notice_and_on_a_list_as_a_dialog(open_page):
    guard, words, facts = site.dialog_block(open_page(Served(START_PAGE)))
    assert guard == "no_list_with_notice" and words == site.NO_LIST_WORDS
    assert facts["dialogs_shown"] == 1
    list_page = page_html(row("one"), after='<div role="dialog" aria-modal="true"><p>x</p></div>')
    assert site.dialog_block(open_page(Served(list_page)))[0] == "dialog_shown"
    assert site.dialog_block(open_page(Served(page_html(row("one"))))) is None


@pytest.mark.parametrize("z_index", [1, -1])
def test_an_overlapping_dialog_stops_only_when_it_covers_the_list(open_page, z_index):
    dialog = ('<div role="dialog" style="position:absolute;inset:0;z-index:%d">x</div>'
              % z_index)
    html = page_html(row("one")).replace('<div id="wrap">', '<div id="wrap" '
                                        'style="position:relative;isolation:isolate">' + dialog)
    html = html.replace('class="postbox"', 'class="postbox" style="background:white"')
    page = open_page(Served(html))
    if z_index > 0:
        with pytest.raises(site.ListStopped) as stop:
            site.list_documents(page)
        assert stop.value.guard == "dialog_shown"
        assert stop.value.facts["other_over_the_list"] == 1
        assert site.dialog_block(page)[0] == "dialog_shown"
    else:
        assert len(site.list_documents(page)) == 1
        assert site.dialog_block(page) is None


def test_the_shape_counts_reach_the_failure_file_as_written():
    from paperpull_core import failure, words
    facts = {"no_list_with_notice": True, "on_postbox_address": 1, "tables_shown": 0,
             "table_rows_shown": 2, "row_links_shown": 0, "row_menus_shown": 0,
             "dialogs_shown": 1}
    assert words.shape_tree(failure._only_safe(facts), words.words_for("comdirect")) == facts
    facts = {"dialog_shown": True, **dict.fromkeys(site._DIALOG_FACT_KEYS, 1)}
    assert words.shape_tree(failure._only_safe(facts), words.words_for("comdirect", site)) == facts


def test_a_run_on_a_signed_in_page_other_than_the_postbox_stops_and_records_nothing(
        servers, tmp_path, monkeypatch):
    """A manual run before the PostBox opens stops with no_visible_rows.
    Nothing is asked or recorded."""
    start, own, other = servers
    page = start('<!doctype html><title>Finanzübersicht</title><main><h1>Übersicht</h1>'
                 '<table><tr><td>Girokonto</td><td>01.07.2026</td></tr></table></main>')
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = str(_config(tmp_path))
    with pytest.raises(run_reporting.ListNotRead):
        comdirect_docs.main(["--config", cfg, "--discover"])
    assert _asked_ids(own) == []
    out = tmp_path / "out"
    failures = [json.loads(f.read_text(encoding="utf-8")) for f in out.rglob("*failure*.json")]
    assert any("no_visible_rows" in json.dumps(f) for f in failures)
    for name in ("progress.json",):
        assert not (out / name).exists() or json.loads((out / name).read_text()) == {}
    found = list(out.rglob("discovery*.json"))
    assert not found or not [r for r in json.loads(found[0].read_text()).values()
                             if isinstance(r, dict) and r.get("title")]


# -- the review of 2833a881 ---------------------------------------------------------------

@pytest.mark.parametrize("control, filtered", [
    ('<button type="button" aria-pressed="true">Nur Kontoauszüge</button>', True),
    ('<div role="tablist"><a role="tab" aria-selected="true" href="#k">Kontoauszüge</a></div>',
     True),
    ('<a href="#s" aria-current="true">Steuer</a>', True),
    ('<button type="button" aria-pressed="true">Alle</button>', False),
    ('<button type="button" aria-pressed="false">Nur Kontoauszüge</button>', False),
])
def test_a_pressed_chosen_or_current_control_around_the_list_is_a_filter(open_page, control,
                                                                         filtered):
    page = open_page(Served(page_html(row("one"), after=control)))
    if filtered:
        _stops(page, "list_filtered")
    else:
        assert len(site.list_documents(page)) == 1


def test_a_one_page_pager_in_the_same_form_before_the_table_says_nothing(open_page):
    html = page_html(row("one"), whole="").replace(
        '<div aria-live="polite"></div>',
        '<div aria-live="polite"></div><div class="news"><p>Seite 1 von 1</p></div>')
    _stops(open_page(Served(html)), "list_not_shown_whole")
    assert site.postbox_facts(open_page(Served(html)))["one_page_shown"] is False


def test_a_one_page_pager_in_the_tables_foot_says_the_list_is_whole(open_page):
    html = page_html(row("one"), whole="",
                     foot='<tfoot><tr><td colspan="4">Seite 1 von 1</td></tr></tfoot>')
    assert len(site.list_documents(open_page(Served(html)))) == 1


@pytest.mark.parametrize("attributes, blocked", [
    ('role="alertdialog" aria-label="Freigabe"', True),
    ('role="dialog" aria-label="Info"', False),
    ('role="dialog" aria-labelledby="b-two"', False),
])
def test_an_inline_dialog_in_a_cell_stops_only_when_blocking(open_page, attributes, blocked):
    dialog = f'<div {attributes}><p>Neu am 01.01.2001</p></div>'
    page = open_page(Served(page_html(row("one", status=dialog), row("two"))))
    if blocked:
        _stops(page, "dialog_shown")
    else:
        assert [(d["date"], d["unread"]) for d in site.list_documents(page)] == [
            ("2026-06-30", False), ("2026-06-30", False)]


def test_a_tan_field_with_autocomplete_off_stops_the_list_unread(open_page):
    dialog = ('<div role="dialog"><label for="tan">TAN</label>'
              '<input id="tan" autocomplete="off" data-trap></div>')
    html = page_html(row("one")).replace("</main>", "</main>" + dialog + TRAP)
    page = open_page(Served(html))
    _stops(page, "dialog_shown")
    assert site.dialog_block(page)[0] == "dialog_shown"
    assert page.evaluate("window.reads") == page.evaluate("window.clicks") == 0


def test_photo_tan_approval_beside_the_postbox_stops_before_a_download(open_page, tmp_path, asked):
    panel = ('<aside role="dialog"><p>Bitte geben Sie den Zugriff in Ihrer '
             '<span>photoTAN-App</span> frei.</p></aside>')
    html = page_html(row("one")).replace("</main>", "</main>" + panel)
    page = open_page(Served(html))
    with pytest.raises(site.ListStopped) as stop:
        _download(page, tmp_path)
    assert stop.value.guard == "dialog_shown"
    assert site.dialog_block(page)[0] == "dialog_shown"
    assert asked == [] and page.evaluate("window.clicks") == 0


@pytest.mark.parametrize("prompt", [
    "Bitte scannen Sie die Grafik mit Ihrer photoTAN-App.",
    "Bitte scannen Sie das Bild mit Ihrem photoTAN-Lesegerät.",
    "Scan the graphic with your photoTAN app.",
])
def test_photo_tan_scan_beside_the_postbox_stops_before_a_download(
        open_page, tmp_path, asked, prompt):
    panel = f'<aside role="dialog"><p>{prompt}</p></aside>'
    page = open_page(Served(page_html(row("one")) + panel))
    _stops(page, "dialog_shown", site.collect_documents)
    _stops(page, "dialog_shown", lambda p: _download(p, tmp_path))
    assert site.dialog_block(page)[0] == "dialog_shown"
    assert asked == [] and page.evaluate("window.clicks") == 0


@pytest.mark.parametrize("field", [
    '<select name="zeitraum"><option>Alle</option><option selected>Letzte 30 Tage</option></select>',
    '<input data-trap type="search" name="query" value="Steuer">',
    '<button type="button" aria-pressed="true" data-dialog-trap>Kontoauszüge</button>',
])
def test_a_filter_in_a_panel_stops_even_when_its_results_say_one_page(open_page, field):
    panel = f'<div role="dialog" aria-label="PostBox Filter">{field}</div>'
    trap = DIALOG_TRAP if 'data-dialog-trap' in field else TRAP
    page = open_page(Served(page_html(row("one"), after=panel + trap)))
    _stops(page, "list_filtered")
    assert page.evaluate("window.reads") == page.evaluate("window.clicks") == 0


def test_a_period_filter_attached_to_the_list_form_beside_main_stops_the_list(open_page):
    panel = ('<aside role="dialog"><select name="zeitraum" form="list">'
             '<option>Alle</option><option selected>Letzte 30 Tage</option>'
             '</select></aside>')
    html = page_html(row("one")).replace("</main>", "</main>" + panel)
    page = open_page(Served(html))
    _stops(page, "list_filtered")
    assert site.postbox_facts(page)["search_filled"] is True
    assert page.evaluate("window.clicks") == 0


@pytest.mark.parametrize("association", ['form="list"', 'aria-controls="tbl"'])
def test_a_pressed_sidebar_filter_associated_with_the_postbox_stops_the_list(
        open_page, association):
    panel = (f'<aside><button type="button" {association} aria-pressed="true">'
             'Nur Kontoauszüge</button></aside>')
    page = open_page(Served(page_html(row("one")) + panel))
    _stops(page, "list_filtered")
    assert site.postbox_facts(page)["search_filled"] is True
    assert page.evaluate("window.clicks") == 0


@pytest.mark.parametrize("hidden", ["", " hidden"])
def test_a_panel_in_the_date_cell_leaves_an_inline_date_whole(open_page, hidden):
    panel = f'<div role="dialog"{hidden}>Neu am 01.01.2001</div>'
    date = "<div>Datum</div><span>30.</span><span>06.2026</span>"
    html = page_html(row("one", date=date, status=panel))
    assert [(d["date"], d["unread"]) for d in site.list_documents(open_page(Served(html)))] == [
        ("2026-06-30", False)]


def test_a_panel_in_the_status_cell_leaves_an_inline_unread_mark_whole(open_page, tmp_path, asked):
    status = (' <span>Un</span><span>gelesen</span>'
              '<div role="dialog" hidden>Info</div>')
    page = open_page(Served(page_html(row("one", status=status), row("two"))))
    assert [d["document_id"] for d in site.collect_documents(page)] == [IDS["two"]]
    assert site.left_aside() == {"unread": 1}
    assert _download(page, tmp_path) == site.LEFT_UNREAD
    assert asked == []


def test_a_split_unread_badge_beside_the_title_leaves_the_row_unread(open_page, tmp_path, asked):
    html = row("one").replace('</a></div></td>',
                              '</a> <span>Un</span><span>gelesen</span></div></td>', 1)
    page = open_page(Served(page_html(html, row("two"))))
    assert [d["document_id"] for d in site.collect_documents(page)] == [IDS["two"]]
    assert _download(page, tmp_path) == site.LEFT_UNREAD
    assert asked == []


@pytest.mark.parametrize("title_label", [True, False])
def test_a_help_link_in_an_inline_panel_is_never_a_title(open_page, title_label):
    panel = ('<div role="dialog"><a href="/hilfe" target="_blank" '
             'aria-label="Hilfe">Hilfe</a></div>')
    html = row("one").replace('</a></div></td>', '</a></div>' + panel + '</td>', 1)
    if not title_label:
        html = html.replace('aria-label="Dokument: Finanzreport one"', '')
    page = open_page(Served(page_html(html)))
    if title_label:
        assert [(d["title"], d["id"]) for d in site.list_documents(page)] == [
            ("Finanzreport one", IDS["one"])]
    else:
        _stops(page, "unrecognized_title")


@pytest.mark.parametrize("top", ["90vh", "110vh"])
def test_a_large_panel_counts_only_where_it_is_inside_the_viewport(open_page, top):
    panel = (f'<div role="dialog" style="position:absolute;left:0;top:{top};'
             'width:100vw;height:60vh">Info</div>')
    page = open_page(Served(page_html(row("one"), after=panel)))
    assert len(site.list_documents(page)) == 1
    assert site.dialog_facts(page)["other_over_the_window"] == 0


def test_a_weiter_button_in_a_side_panel_is_no_sign_of_another_page(open_page):
    panel = '<div role="dialog" aria-label="Info"><button type="button">Weiter</button></div>'
    page = open_page(Served(page_html(row("one"), after=panel)))
    assert len(site.list_documents(page)) == 1
    assert site.postbox_facts(page)["further_page_shown"] is False


def test_the_postbox_reads_through_the_inline_panels_from_the_failure_shape(open_page, asked):
    def panel(index):
        button = '<button type="button">Info</button>' if index < 29 else ''
        link = '<a href="#info">Info</a>' if index < 15 else ''
        return ('<div role="dialog" aria-label="Info"><span data-dialog-trap>Neu am 01.01.2001</span> '
                '<input type="search" data-trap value="example">' + button + link + '</div>')

    rows = [row(str(n), status=panel(n), address=PATH + f'{n:032d}' + QUERY,
                title_href=PATH + f'{n:032d}').replace('<div role="dialog" aria-label="Optionen"',
                                                       '<div role="dialog" style="display:none"')
            for n in range(12)]
    beside = '<header>' + panel(12) + '</header>' + ''.join(panel(n) for n in range(13, 30))
    html = page_html(*rows).replace('</main>', '</main>' + beside +
                                    '<div role="dialog" hidden></div>' + TRAP + DIALOG_TRAP)
    page = open_page(Served(html))
    listed = site.list_documents(page)
    assert len(listed) == 12 and all(not d["unread"] for d in listed)
    assert site.postbox_facts(page)["rows"] == 12
    assert site.dialog_block(page) is None
    assert site.dialog_facts(page) == {
        "dialogs": 43, "dialogs_shown": 30, "other": 30, "other_in_a_row": 12,
        "other_in_header": 1, "other_in_main": 12, "other_beside_main": 18,
        "other_alert": 0, "other_modal": 0, "other_fixed": 0, "other_over_the_window": 0,
        "other_over_the_list": 0, "other_with_a_field": 30, "other_with_a_button": 29,
        "other_with_a_link": 15, "other_unnamed": 0}
    assert page.evaluate("window.reads") == page.evaluate("window.clicks") == 0
    assert asked == []


def test_the_rows_own_menu_panel_shown_open_is_no_stop(open_page):
    html = row("one").replace('id="p-one" tabindex="-1" style="display:none"',
                              'id="p-one" tabindex="-1"')
    assert len(site.list_documents(open_page(Served(page_html(html))))) == 1


def test_a_status_drawn_by_the_pages_style_makes_a_row_unread(open_page):
    style = ('<style>[data-status="ungelesen"]::before { content: attr(data-status); }'
             '.flag::after { content: "Neu"; }</style>')
    page = open_page(Served(page_html(
        row("one", status=' <span data-status="ungelesen"></span>'),
        row("two", status=' <span class="flag"></span>'), row("three"), after=style)))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport three"]


def test_a_hidden_bold_part_of_a_title_leaves_a_row_read(open_page):
    html = row("one", title_html='Finanzreport one<strong style="display:none">x</strong>')
    page = open_page(Served(page_html(html)))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport one"]


def test_a_pilot_passes_a_document_that_keeps_failing_and_moves_on(servers, tmp_path,
                                                                   monkeypatch):
    start, own, other = servers
    own.answers[PATH + IDS["one"]] = (404, {"Content-Type": "text/html"}, b"<p>weg</p>")
    page = start(page_html(row("one", date="02.07.2026"), row("two", date="01.07.2026")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = str(_config(tmp_path, pilot_count=1))
    # One document failed, which the run's code says.
    assert comdirect_docs.main(["--config", cfg, "--pilot"]) == 1
    assert _asked_ids(own) == [IDS["one"], IDS["two"]]


def test_a_document_address_the_browser_cannot_read_is_refused_for_its_row(open_page, asked):
    html = row("one", address="https://[bad/itx/postfachakt/dokumentansicht/id/" + IDS["one"])
    _stops(open_page(Served(page_html(html))), "document_address_refused")
    assert asked == []


# -- the review of 00f6071d ---------------------------------------------------------------

def test_a_way_back_beside_another_widgets_one_page_pager_stops_a_form_less_list(open_page):
    html = page_html(row("one"), whole="").replace('<form id="list" action="/itx/postboxliste" '
                                                    'method="post">', '<div id="list">')
    html = html.replace("</form></main>", "</div></main>")
    html = html.replace('</table></div></div>', '</table></div></div><a href="?p=1">Zurück</a>'
                        '<section class="news"><p>Seite 1 von 1</p></section>')
    assert "<form id=\"list\"" not in html
    _stops(open_page(Served(html)), "further_page_shown")


@pytest.mark.parametrize("current", ["page", "true", "step", "location"])
def test_a_link_marked_current_in_any_way_around_the_list_is_a_filter(open_page, current):
    control = '<a href="#k" aria-current="%s">Kontoauszüge</a>' % current
    _stops(open_page(Served(page_html(row("one"), after=control))), "list_filtered")


def test_a_link_marked_not_current_is_no_filter(open_page):
    control = '<a href="#k" aria-current="false">Kontoauszüge</a>'
    assert len(site.list_documents(open_page(Served(page_html(row("one"), after=control))))) == 1


@pytest.mark.parametrize("html", [
    _link_says("Download (5,–)"),
    _link_says("Download (5,—)"),
    _link_says("Download", 'aria-describedby="fee-one"',
               '<span id="fee-one"><img alt="Gebühr: 5 Euro" src="data:,"></span>'),
    _link_says("Download", 'aria-describedby="fee-one"',
               '<span id="fee-one"><i aria-label="Kostenpflichtig"></i></span>'),
])
def test_a_price_with_any_dash_or_in_a_described_icon_stops_the_list(open_page, asked, html):
    _stops(open_page(Served(page_html(html))), "document_link_not_safe")
    assert asked == []


def test_a_pilot_with_max_docs_asks_for_no_more_even_when_each_fails(servers, tmp_path,
                                                                     monkeypatch):
    start, own, other = servers
    for key in ("one", "two", "three"):
        own.answers[PATH + IDS[key]] = (503, {"Content-Type": "text/html"}, b"<p>spaeter</p>")
    page = start(page_html(row("one", date="03.07.2026"), row("two", date="02.07.2026"),
                           row("three", date="01.07.2026")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = str(_config(tmp_path))
    comdirect_docs.main(["--config", cfg, "--pilot", "--max-docs", "1"])
    assert _asked_ids(own) == [IDS["one"]]


def test_a_pilot_with_no_max_docs_asks_for_at_most_twice_its_count(servers, tmp_path,
                                                                   monkeypatch):
    start, own, other = servers
    for key in ("one", "two", "three"):
        own.answers[PATH + IDS[key]] = (503, {"Content-Type": "text/html"}, b"<p>spaeter</p>")
    page = start(page_html(row("one", date="03.07.2026"), row("two", date="02.07.2026"),
                           row("three", date="01.07.2026")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = str(_config(tmp_path, pilot_count=1))
    comdirect_docs.main(["--config", cfg, "--pilot"])
    assert _asked_ids(own) == [IDS["one"], IDS["two"]]


def test_a_failed_download_again_in_a_pilot_moves_on_though_a_saved_copy_holds(
        servers, tmp_path, monkeypatch):
    start, own, other = servers
    page = start(page_html(row("one", date="02.07.2026"), row("two", date="01.07.2026")))
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    cfg = str(_config(tmp_path, pilot_count=1))
    assert comdirect_docs.main(["--config", cfg, "--pilot"]) == 0
    assert _asked_ids(own) == [IDS["one"]]
    own.answers[PATH + IDS["one"]] = (404, {"Content-Type": "text/html"}, b"<p>weg</p>")
    comdirect_docs.main(["--config", cfg, "--pilot", "--redownload"])
    assert _asked_ids(own) == [IDS["one"], IDS["one"], IDS["two"]]


def test_a_menu_button_whose_label_says_unread_leaves_a_row_read(open_page):
    """The row's menu button says what it offers, not what the row is, so
    its label is never read for unread (review of the mutation run)."""
    html = row("one").replace('aria-label="Auswahl öffnen"',
                              'aria-label="Optionen, als ungelesen markieren"')
    page = open_page(Served(page_html(html, row("two"))))
    assert [d["title"] for d in site.collect_documents(page)] == ["Finanzreport one",
                                                                  "Finanzreport two"]


def _run_on(browser, html, tmp_path, monkeypatch, *args):
    context = browser.new_context()
    context.route("**/*", Served(html))
    page = context.new_page()
    page.goto(LIST_URL)
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    try:
        comdirect_docs.main(["--config", str(_config(tmp_path)), *args])
    finally:
        context.close()


@pytest.mark.parametrize("filters, expected", [
    pytest.param(
        '<aside><button type="button" aria-controls="tbl" aria-pressed="true">'
        'Nur Kontoauszüge</button></aside>',
        {"filter_controls": 1, "filter_pressed_controls": 1, "filter_controls_outside_list": 1},
        id="sidebar"),
    pytest.param(
        '<input form="list" type="date" value="2025-12-01">'
        '<input form="list" type="date" value="2025-12-31" id="until">'
        '<script>document.getElementById("until").value = "2026-01-31";</script>',
        {"filter_date_fields": 2, "filter_date_fields_at_default": 1}, id="date-range"),
])
def test_a_list_filtered_stop_among_48_dialogs_names_what_matched(open_page, filters, expected):
    layers = '<div role="dialog" hidden></div>' * 47
    page = open_page(Served(page_html(row("one")) + filters + layers))
    assert page.locator('[role="dialog"]').count() == 48
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "list_filtered"
    assert {key: count for key, count in stop.value.facts.items() if count} == expected
    assert page.evaluate("window.clicks") == 0


def test_no_list_with_notice_counts_hidden_document_rows_separately(open_page):
    link = '<a href="/details" target="_blank" aria-label="Details">Details</a>'
    table = '<table>' + f'<tr><td>{link}</td></tr>' * 3 + '<tr><td>Example</td></tr></table>'
    other = '<table>' + '<tr><td>Example</td></tr>' * 4 + '</table>'
    notices = '<div role="dialog"><p>Notice</p></div>' * 10
    html = '<!doctype html><main>' + table + other + '</main>' + notices + SCRIPT
    page = open_page(Served(html))
    counts = {"on_postbox_address": 0, "tables_shown": 2, "table_rows_shown": 8,
              "row_links_shown": 3, "row_menus_shown": 0, "dialogs_shown": 10,
              "document_rows_hidden": 0}
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "no_list_with_notice"
    assert stop.value.facts == counts
    assert page.evaluate("window.clicks") == 0

    hidden_table = '<table hidden>' + row("one") + '</table>'
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(open_page(Served(html + hidden_table)))
    assert stop.value.guard == "no_list_with_notice"
    assert stop.value.facts == {**counts, "document_rows_hidden": 1}


@pytest.mark.parametrize("guard, counts", [
    ("list_filtered", {"filter_date_fields": 1, "filter_date_fields_at_default": 1}),
    ("no_list_with_notice", {"document_rows_hidden": 1}),
])
def test_the_list_stop_writes_only_known_counts(guard, counts, tmp_path, monkeypatch):
    got = {**counts, "unlisted_field": 47123}
    page = Mock(url=LIST_URL)
    monkeypatch.setattr(site, "looks_signed_out", lambda p: False)
    if guard == "list_filtered":
        seen = {"rows": [{}], "hidden": 0, "tables": 1, "strays": 0, "filtered": True,
                "filterFacts": got}
    else:
        seen = {"dialog": True}
        page.locator.return_value.count.return_value = 0
        page.evaluate.return_value = {"href": LIST_URL, **got}
    monkeypatch.setattr(site, "_settled_rows", lambda p: seen)
    monkeypatch.setattr(comdirect_docs.App, "page", lambda self: page)
    with pytest.raises(run_reporting.ListNotRead):
        comdirect_docs.main(["--config", str(_config(tmp_path)), "--discover"])
    (path,) = list((tmp_path / "out").rglob("*failure*.json"))
    assert json.loads(path.read_text(encoding="utf-8"))["extra"] == {guard: True, **counts}


def test_the_no_list_stop_reaches_the_discover_failure_file(browser, tmp_path, monkeypatch,
                                                            asked):
    with pytest.raises(run_reporting.ListNotRead):
        _run_on(browser, START_PAGE, tmp_path, monkeypatch, "--discover")
    files = list((tmp_path / "out").rglob("*failure*.json"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    extra = json.loads(text)["extra"]
    assert extra == {"no_list_with_notice": True, **COUNTS}
    assert "Neu bei uns" not in text and "Willkommen" not in text


def test_a_key_the_page_adds_to_the_no_list_counts_never_reaches_the_file(
        browser, tmp_path, monkeypatch, asked):
    monkeypatch.setattr(site, "_SHAPE_JS",
                        "(arg) => Object.assign((%s)(arg), {code: 47123, extra_47123: 7, "
                        "table_rows_shown: 4711000})" % site._SHAPE_JS)
    with pytest.raises(run_reporting.ListNotRead):
        _run_on(browser, START_PAGE, tmp_path, monkeypatch, "--discover")
    (path,) = list((tmp_path / "out").rglob("*failure*.json"))
    text = path.read_text(encoding="utf-8")
    extra = json.loads(text)["extra"]
    assert extra == {"no_list_with_notice": True, **COUNTS, "table_rows_shown": 1000}
    assert "47123" not in text and "4711000" not in text


def test_the_no_list_stop_reaches_both_diagnose_files(browser, tmp_path, monkeypatch, asked):
    monkeypatch.setattr(site, "detect_security_challenge",
                        lambda p: pytest.fail("the page's words were read"))
    _run_on(browser, START_PAGE, tmp_path, monkeypatch, "--diagnose")
    out = tmp_path / "out"
    detailed = json.loads(next(out.rglob("diagnose-documents.json")).read_text(encoding="utf-8"))
    assert detailed["stopped"]["reason"] == "no_list_with_notice"
    assert detailed["stopped"]["facts"] == {"no_list_with_notice": True, **COUNTS}
    survey = next(out.rglob("survey-diagnose-*.json")).read_text(encoding="utf-8")
    assert json.loads(survey)["extra"]["stopped"]["facts"] == {"no_list_with_notice": True,
                                                              **COUNTS}
    for text in (json.dumps(detailed), survey):
        assert "Neu bei uns" not in text and "Willkommen" not in text


def test_an_empty_postbox_at_its_address_is_not_called_closed(open_page):
    page = open_page(Served(page_html()))
    page.goto(site.BASE + "/itx/posteingangsuche?execution=e1s1")
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "no_visible_rows"
    assert str(stop.value) == site.OPEN_NO_ROWS_WORDS
    assert "probably not open" not in str(stop.value) and "finished loading" in str(stop.value)
    guard, words, facts = (None, None, None)
    page2 = open_page(Served(START_PAGE))
    page2.goto(site.BASE + "/itx/posteingangsuche")
    guard, words, facts = site.dialog_block(page2)
    assert guard == "no_list_with_notice" and words == site.OPEN_NO_LIST_WORDS
    assert facts["on_postbox_address"] == 1


def test_the_open_postbox_words_reach_the_failure_file_writer_as_counts_only():
    from paperpull_core import failure, words
    facts = {"no_list_with_notice": True, "on_postbox_address": 1, "tables_shown": 1}
    assert words.shape_tree(failure._only_safe(facts), words.words_for("comdirect")) == facts
