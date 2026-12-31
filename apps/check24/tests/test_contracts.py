"""CHECK24's activities, each contract's documents and each PDF, in a browser.

Everything here is made up, in the shape the tester's recording shows (#290).
A page of activities asks for /??/api/activities on its own host, an
activity's link opens a page at /??/<id> on another, that page asks for its
own address with /documents on the end, and a document is at
/ajax/<word>/document/<64>/<32>/<digits>. The words the recording kept only
as shapes are invented here, as are every name, id and date.

Chromium is started and asks two servers on this computer, one standing for
the Kundenbereich and one for a product's host, and a third that must never
be asked. The app's own check of a host is pointed at the first two, and
everything else is the app's own.
"""
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from pypdf import PdfWriter

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import storage  # noqa: F401  binds this provider's AppSpec
import check24_docs as app_mod
import check24_site as site
from paperpull_core import browser as browser_launcher
from paperpull_core import failure, listing, tabs, testkit
from paperpull_core.run_reporting import ListNotRead
from paperpull_core.urls import sign_in_address

REAL_IS_SAFE_URL = site.is_safe_url
REAL_ACTIVITIES_URL = site.ACTIVITIES_URL


def _pdf(width=200) -> bytes:
    document = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=width, height=200)
    # As large as a document.
    writer.add_metadata({"/Subject": "zorvex " * 600})
    writer.write(document)
    return document.getvalue()


PDF = _pdf()


def contract_id(n) -> str:
    return "%03dabc%02ddefghi%dxy%d" % (n, n, n % 10, n % 10)


def activity(n, *, link=None, label="Strom", key="energy", **more):
    out = {"id": "akt-%d" % n, "date": "2026-02-01T08:00:00", "product": {
        "key": key, "label": label, "productGroupKey": key, "zzzz": "x"},
        "link": {"link": link, "target": "x", "caption": "x"},
        "status": {"key": "x", "text": "Zorvex"}, "zzzData": {"orderId": contract_id(n)}}
    out.update(more)
    return out


def document(n, *, name="Rechnung", day="2026-03-31 10:11:12", kind="invoice", text="", sign=None,
             path=None):
    return {"type": kind, "name": name, "description": text, "datetime_changed": day,
            "download_url": path or address(n, sign)}


def address(n, sign=None) -> str:
    return "/ajax/zzzzzzz/document/%064x/%032x/%010d" % (n, sign or n, 1700000000 + n)


class Served:
    """What the made-up CHECK24 answers, and every address it was asked."""

    def __init__(self):
        self.activities, self.contracts, self.files = [], {}, {}
        self.body = None            # the activities answer, when it is not the usual one
        self.pages = {}             # a page by path, as html or ("redirect", where)
        self.status = {}            # a status by path
        self.kinds = {}             # a content type by path
        self.asked, self.elsewhere, self.posts = [], [], []
        self.cookie = True          # a document needs the contract page's cookie
        self.portal = self.product = self.other = ""

    def count(self, part) -> int:
        return sum(1 for p in self.asked if part in p)


CONTRACT_PAGE = """<h1>Zorvex</h1><button>Vertrag kündigen</button>
<script>fetch(location.pathname + '/documents'); fetch(location.pathname + '/actions')</script>"""


@pytest.fixture
def served(monkeypatch):
    here = Served()

    class Handler(BaseHTTPRequestHandler):
        def _say(self, status, kind, body, **headers):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            for k, v in headers.items():
                self.send_header(k.replace("_", "-"), v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, value, status=200):
            self._say(status, "application/json", json.dumps(value).encode())

        def do_POST(self):
            here.posts.append(self.path)
            self._say(200, "text/html", b"posted")

        def do_GET(self):
            path = self.path.split("?")[0]
            here.asked.append(self.path)
            if path in here.status:
                self._say(here.status[path], here.kinds.get(path, "text/plain"), b"no")
            elif path in here.pages:
                got = here.pages[path]
                if isinstance(got, tuple):
                    self._say(302, "text/plain", b"", Location=got[1])
                else:
                    self._say(200, "text/html", got.encode())
            elif path == "/user/account/activities.html":
                self._say(200, "text/html", b"<h1>x</h1><script>fetch('/zz/api/activities')</script>")
            elif path == "/zz/api/activities":
                body = here.body() if callable(here.body) else here.body
                self._json(body if body is not None else {
                    "activities": here.activities, "years": [{"key": "a", "label": "b"}]})
            elif path.endswith("/actions"):
                self._json({"success": True, "data": []})
            elif path.endswith("/documents"):
                got = here.contracts.get(path.split("/")[-2])
                got = got(here) if callable(got) else got
                self._json(got if isinstance(got, dict) else {"success": True, "data": got or []})
            elif path.startswith("/ajax/"):
                got = here.files.get(path)
                if got is None or (here.cookie and "seen=1" not in (self.headers.get("Cookie") or "")):
                    self._say(403, "text/plain", b"no")
                else:
                    self._say(200, here.kinds.get(path, "application/pdf"), got)
            else:
                self._say(200, "text/html", CONTRACT_PAGE.encode(), Set_Cookie="seen=1; Path=/")

        def log_message(self, *a):
            pass

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            here.elsewhere.append(self.path)
            self.send_response(200)
            script = self.path == "/worker.js"
            self.send_header("Content-Type", "text/javascript" if script else "text/html")
            self.end_headers()
            if script:
                self.wfile.write(b"onfetch = e => e.respondWith(fetch(e.request))")

        def log_message(self, *a):
            pass
    servers = [ThreadingHTTPServer(("localhost", 0), Handler),
               ThreadingHTTPServer(("127.0.0.1", 0), Handler),
               ThreadingHTTPServer(("127.0.0.1", 0), Other)]
    for server in servers:
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    here.portal = "http://localhost:%d" % servers[0].server_port
    here.product = "http://127.0.0.1:%d" % servers[1].server_port
    here.other = "http://127.0.0.1:%d" % servers[2].server_port
    real_join = site._join
    monkeypatch.setattr(site, "is_safe_url", lambda url: (url or "").startswith(
        (here.portal + "/", here.product + "/")))
    # The app joins a row's address to https, which these servers do not speak.
    monkeypatch.setattr(site, "_join", lambda base, href: real_join(
        base.replace("https://", "http://"), href))
    monkeypatch.setattr(site, "ACTIVITIES_URL", here.portal + "/user/account/activities.html")
    # A contract's host is the second server, whatever page is asked of it.
    monkeypatch.setattr(site, "CONTRACT_HOST_RE", re.compile(
        re.escape(here.product.split("//")[1])), raising=False)
    monkeypatch.setattr(site, "DRAWN_MS", 250, raising=False)
    monkeypatch.setattr(site, "PAUSE_MS", 1)
    # A browser that was not attached never shows a tab made behind, so the
    # core's wait for one is short. The attached one below gets it whole.
    monkeypatch.setattr(tabs, "_BEHIND_LOOKS", 1)
    monkeypatch.setattr(site, "ANSWER_MS", 4000)
    monkeypatch.setattr(site, "OTHER_PAGE_MS", 1000)
    site.reset()
    yield here
    site.reset()
    for server in servers:
        server.shutdown()
        server.server_close()


def give(served, n, *rows, **more):
    """One activity whose contract holds these documents, each with a PDF."""
    served.activities.append(activity(n, link="%s/zz/%s?zzzzzzzz=1" % (served.product, contract_id(n)),
                                      **more))
    served.contracts[contract_id(n)] = list(rows)
    for row in rows:
        served.files[row["download_url"]] = PDF


@pytest.fixture(scope="module")
def attached_url(tmp_path_factory):
    """Where a browser started as a program of its own is attached to, as a
    run attaches to the person's, or "" where none opens a port. Started
    before this module's driver, since the core's helper runs one too."""
    pytest.importorskip("playwright.sync_api")
    found = browser_launcher.browser_candidates(mode=browser_launcher.BUNDLED)
    if not found:
        yield ""
        return
    try:
        with testkit.drawn_browser(found[0][1],
                                   lambda: tmp_path_factory.mktemp("attached-profile")) as url:
            yield url
    except testkit.NoDebugPort:
        yield ""


@pytest.fixture(scope="module")
def driver(attached_url):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as started:
        yield started


@pytest.fixture(scope="module")
def chromium(driver):
    browser = driver.chromium.launch()
    yield browser
    browser.close()


@pytest.fixture
def page(chromium, served):
    """The person's own tab, left on a signed-in page."""
    context = chromium.new_context()
    page = context.new_page()
    served.pages["/start"] = "<h1>Kundenbereich</h1>"
    page.goto(served.portal + "/start")
    yield page
    context.close()


def test_every_contracts_documents_are_listed_and_the_persons_tab_is_left_alone(served, page):
    give(served, 1, document(11), document(12, name="Vertragsunterlagen", day="01.04.2026"))
    give(served, 2, document(21), label="Handytarif", key="mobile")
    got = site.collect_documents(page)
    assert [(d["title"], d["date"], d["account"]) for d in got] == [
        ("Rechnung", "2026-03-31", "Strom " + contract_id(1)[-4:].upper()),
        ("Vertragsunterlagen", "2026-04-01", "Strom " + contract_id(1)[-4:].upper()),
        ("Rechnung", "2026-03-31", "Handytarif " + contract_id(2)[-4:].upper())]
    assert site.list_is_whole()
    assert len({d["document_id"] for d in got}) == 3
    assert page.url == served.portal + "/start"
    # The run's own tab is closed again, and nothing was sent or downloaded.
    assert page.context.pages == [page]
    assert served.posts == [] and served.count("/ajax/") == 0


def test_an_attached_browser_is_read_and_guarded_in_a_tab_behind(
        served, attached_url, driver, tmp_path, monkeypatch):
    """As a run has it. The run's tab is made behind the person's, each page
    load of it is still checked, and it is closed again."""
    if not attached_url:
        pytest.skip("the browser opened no debugging port")
    attached = driver.chromium.connect_over_cdp(attached_url)
    monkeypatch.setattr(tabs, "_BEHIND_LOOKS", 40)
    give(served, 1, document(11))
    give(served, 2)
    served.pages["/zz/" + contract_id(2)] = ("redirect", served.other + "/elsewhere")
    served.pages["/start"] = "<h1>Kundenbereich</h1>"
    context = attached.contexts[0]
    page = context.new_page()
    page.goto(served.portal + "/start")
    before = len(context.pages)
    one, = site.collect_documents(page)
    assert site.facts()["skipped"] == {"left_check24": 1} and served.elsewhere == []
    assert take(page, tmp_path, one) is True
    assert len(context.pages) == before and page.url == served.portal + "/start"
    page.close()


# -- what is passed over ----------------------------------------------------------

def skipped(served, page) -> dict:
    site.collect_documents(page)
    assert not site.list_is_whole()
    return site.facts()["skipped"]


def test_an_activity_of_another_kind_is_passed_over_and_the_rest_is_read(served, page):
    give(served, 1, document(11))
    served.pages["/reise/buchung.html"] = "<h1>Reise</h1>"
    served.pages["/zz/" + contract_id(9)] = "<h1>Another contract page, with no list</h1>"
    served.activities += [
        activity(2, link=served.product + "/reise/buchung.html", key="travel", label="Reise"),
        activity(3, link=served.product + "/zz/" + contract_id(9)),
        activity(4, link=None), activity(5, link=served.other + "/partner"), "not an activity"]
    give(served, 6, document(61))
    got = site.collect_documents(page)
    assert [d["document_id"] for d in got] and len(got) == 2
    assert site.facts()["skipped"] == {"another_address": 1, "no_documents_asked": 1, "no_link": 1,
                                       "left_check24": 1, "not_readable": 1}
    assert not site.list_is_whole()
    each = site.facts()["each_skipped"]
    # The address the recording does not show was never asked, and its shape
    # is told in counts.
    assert served.count("buchung") == 0
    assert each[0] == {
        "product": "travel", "why": "another address", "times": 1, "on_site": True,
        "host_labels": 4, "host_length": 3, "path_fields": 2, "path_length": [5, 12],
        "path_holds": ["letters", "other"], "query_fields": 0, "query_length": [],
        "with_fragment": False, "names_an_action": False,
        "forms": {"host_form": True, "path_form": False, "query_form": True, "id_at": 0,
                  "path_ends_with_separator": False}}
    assert served.elsewhere == []


@pytest.mark.parametrize("answer, why", [
    ({"success": False, "data": []}, "documents_shape_not_known"),
    ({"success": True, "data": {"a": 1}}, "documents_shape_not_known"),
    ({"success": True}, "documents_shape_not_known"),
    ({"documents": []}, "documents_shape_not_known"),
])
def test_an_answer_of_another_kind_is_passed_over(served, page, answer, why):
    give(served, 1)
    served.contracts[contract_id(1)] = answer
    assert skipped(served, page) == {why: 1}


@pytest.mark.parametrize("status, kind, why", [
    (500, "application/json", "documents_not_answered"), (200, "text/html", "documents_not_json"),
    (200, "application/json", "documents_unreadable")])
def test_a_documents_call_that_is_not_answered_is_passed_over(served, page, status, kind, why):
    give(served, 1)
    give(served, 2, document(21))
    served.status["/zz/%s/documents" % contract_id(1)] = status
    served.kinds["/zz/%s/documents" % contract_id(1)] = kind
    assert skipped(served, page) == {why: 1}
    assert site.facts()["rows"]["taken"] == 1


def test_a_contract_with_no_documents_is_read_and_the_list_is_whole(served, page):
    give(served, 1)
    assert site.collect_documents(page) == [] and site.list_is_whole()
    assert site.facts()["contracts"]["without_documents"] == 1


def test_two_activities_of_one_contract_give_its_documents_once(served, page):
    give(served, 1, document(11))
    served.activities.append(activity(8, link=served.activities[0]["link"]["link"]))
    served.activities.append(activity(9, link="%s/zz/%s?zzzzzzzzz=" % (served.product, contract_id(1))))
    assert len(site.collect_documents(page)) == 1
    assert site.list_is_whole()
    assert site.facts()["contracts"]["seen_again"] == 2 and site.facts()["rows"]["listed"] == 1


def test_a_part_of_the_answers_this_app_does_not_know_is_never_called_whole(served, page):
    give(served, 1, document(11))
    served.body = {"activities": served.activities, "total": 40}
    assert len(site.collect_documents(page)) == 1 and not site.list_is_whole()
    served.body = None
    served.contracts[contract_id(1)] = {"success": True, "data": [document(11)], "next": "x"}
    assert len(site.collect_documents(page)) == 1 and not site.list_is_whole()


def test_a_documents_question_with_a_query_is_never_called_whole(served, page):
    give(served, 1, document(11))
    served.pages["/zz/" + contract_id(1)] = (
        "<script>fetch(location.pathname + '/documents?page=1')</script>")
    assert len(site.collect_documents(page)) == 1 and not site.list_is_whole()


LINK = '<ul><li><a href="/ajax/zzzzzzz/document/x">Zorvex</a></li></ul>'


@pytest.mark.parametrize("beside, whole", [
    (LINK + "<button>Mehr anzeigen</button>", False),
    ("<button>Weitere Dokumente</button>", False), ("<button>Mehr Dokumente (3)</button>", False),
    ("<button>Weitere</button>", False),
    ("<button>Weitere Dokumente zum Tarif im Hilfebereich</button>", True),
    (LINK + "<button>Weitere Dokumente laden</button>", False),
    (LINK + "<a href='#'>Nächste Seite</a>", False), (LINK + "<button>2</button>", False),
    (LINK + "<button aria-label='Next'>x</button>", False),
    (LINK + "<div class='Pagination'><a href='#'>x</a></div>", False),
    (LINK + "<button style='display:none'>Mehr anzeigen</button>", True),
    (LINK + "<button>Mehr Details anzeigen</button><button>Vertrag ansehen</button>", True),
    (LINK, True), ("<p>Zorvex</p>", True)])
def test_a_control_that_brings_more_documents_is_never_called_whole(served, page, beside, whole):
    give(served, 1, document(11))
    served.pages["/zz/" + contract_id(1)] = (
        '<meta charset="utf-8"><main>%s</main><script>fetch(location.pathname + "/documents")'
        '</script>' % beside)
    assert len(site.collect_documents(page)) == 1
    assert site.list_is_whole() is whole


@pytest.mark.parametrize("beside, whole", [
    ("<button>Next</button>", False), ("<a href='#'>Nächste Seite</a>", False),
    ("<button>2</button><p>Zorvex</p>", True), ("<p>Zorvex</p>", True)])
def test_a_contract_whose_first_answer_is_empty_is_looked_at_too(served, page, beside, whole):
    give(served, 1)
    served.pages["/zz/" + contract_id(1)] = (
        '<meta charset="utf-8">%s<script>fetch(location.pathname + "/documents")</script>' % beside)
    assert site.collect_documents(page) == []
    assert site.list_is_whole() is whole


ROW = "<ul><li><a href='/zz/%s?zzzzzzzz=1'>Zorvex</a></li></ul>" % contract_id(1)


@pytest.mark.parametrize("shows, whole", [
    ("<button>Next</button>", False), (ROW + "<button>Next</button>", False),
    (ROW + "<button>2</button>", False), ("<button>Weitere Aktivitäten laden</button>", False),
    (ROW + "<button>Vertrag ansehen</button>", True), (ROW, True)])
def test_a_control_that_brings_more_activities_is_never_called_whole(served, page, shows, whole):
    give(served, 1, document(11))
    served.pages["/user/account/activities.html"] = (
        '<meta charset="utf-8"><main>%s</main><script>fetch("/zz/api/activities")</script>' % shows)
    assert len(site.collect_documents(page)) == 1
    assert site.list_is_whole() is whole


def test_a_next_button_in_an_activities_footer_is_counted(served, page):
    give(served, 1, document(11))
    travel = "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    served.pages["/user/account/activities.html"] = (
        '<main><ul><li><a href="%s%s">Reise</a></li></ul></main>'
        '<footer><button>Next</button></footer><script>fetch("/zz/api/activities")</script>'
        % (served.product, travel))
    assert len(site.collect_documents(page)) == 1
    assert not site.list_is_whole()
    assert site.facts()["activities"]["with_a_paging_control"] == 1


@pytest.mark.parametrize("control", [
    '<button disabled>Next</button>',
    '<a role="link" aria-disabled="true">Next</a>',
], ids=["native", "aria"])
def test_a_disabled_next_control_in_an_activities_footer_leaves_the_list_whole(served, page, control):
    give(served, 1, document(11))
    served.pages["/user/account/activities.html"] = (
        '<main>%s</main><footer>%s</footer>'
        '<script>fetch("/zz/api/activities")</script>' % (ROW, control))
    assert len(site.collect_documents(page)) == 1
    assert site.list_is_whole()


def test_a_next_button_in_a_travel_contract_footer_is_counted(served, page):
    travel = "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    give(served, 1, document(11))
    served.activities[0]["link"]["link"] = served.product + travel
    served.pages[travel] = (
        '<main>%s</main><footer><button>Next</button></footer>'
        '<script>fetch(location.pathname + "/documents")</script>' % LINK)
    assert len(site.collect_documents(page)) == 1
    assert not site.list_is_whole()
    assert site.facts()["contracts"]["with_a_paging_control"] == 1


TWICE = """<script>fetch('/zz/api/activities%s').then(() => fetch('/zz/api/activities'))</script>"""


@pytest.mark.parametrize("query, first, whole", [
    ("", "same", True), ("", "fewer", False), ("?page=1", "same", False), ("", "shape", False)])
def test_every_answer_of_the_activities_is_weighed(served, page, query, first, whole):
    give(served, 1, document(11))
    give(served, 2, document(21))
    last = {"activities": served.activities}
    answers = [{"same": last, "fewer": {"activities": served.activities[:1]},
                "shape": {"items": []}}[first], last]
    served.body = lambda: answers.pop(0) if len(answers) > 1 else answers[0]
    served.pages["/user/account/activities.html"] = TWICE % query
    assert len(site.collect_documents(page)) == 2
    assert site.list_is_whole() is whole


def test_a_page_that_stops_answering_is_given_up_on(served, page, monkeypatch):
    """Its script never ends, so a look at it without a time limit never
    would either. The next contract is still tried, and the run ends."""
    monkeypatch.setattr(site, "LOOK_MS", 1000, raising=False)
    monkeypatch.setattr(site, "LOAD_MS", 3000)
    give(served, 1, document(11))
    served.pages["/zz/" + contract_id(1)] = (
        "<script>fetch(location.pathname + '/documents');"
        "document.querySelectorAll = () => { for (;;) {} }</script>")
    started = time.monotonic()
    assert len(site.collect_documents(page)) == 1
    assert time.monotonic() - started < 30
    assert site.facts()["contracts"]["page_not_readable"] == 1 and not site.list_is_whole()


LATE = """<script>const asked = fetch(location.pathname + '/documents');
asked.then(() => setTimeout(() => fetch(location.pathname + '/documents'), %d))</script>"""


@pytest.mark.parametrize("wait", [0, 700])
@pytest.mark.parametrize("first, whole", [("same", True), ("fewer", False), ("error", False)])
def test_every_answer_of_a_contract_is_weighed(served, page, monkeypatch, first, whole, wait):
    """The second one comes at once, or while the page is looked at."""
    monkeypatch.setattr(site, "DRAWN_MS", 1500)
    give(served, 1, document(11), document(12, name="B"))
    both = served.contracts[contract_id(1)]
    answers = [{"same": both[::-1], "fewer": both[:1], "error": {"success": False}}[first], both]
    served.contracts[contract_id(1)] = lambda here: (
        answers.pop(0) if len(answers) > 1 else answers[0])
    served.pages["/zz/" + contract_id(1)] = LATE % wait
    assert len(site.collect_documents(page)) == 2
    assert site.list_is_whole() is whole


@pytest.mark.parametrize("begun", [True, False])
def test_an_answer_still_on_its_way_makes_the_list_not_whole(served, page, monkeypatch, begun):
    """The second answer has begun and is not whole, or has not begun."""
    give(served, 1, document(11))
    served.pages["/zz/" + contract_id(1)] = LATE % 0
    done, heard, seen = site._Tab._done, site._Tab._heard, []

    def first_only(tab, request):
        if request.url.endswith("/documents"):
            seen.append(request)
            if len(seen) > 1:
                return
        done(tab, request)
    monkeypatch.setattr(site._Tab, "_done", first_only)
    if not begun:
        answers = []

        def first_heard(tab, response):
            if response.url.endswith("/documents"):
                answers.append(response)
                if len(answers) > 1:
                    return
            heard(tab, response)
        monkeypatch.setattr(site._Tab, "_heard", first_heard)
    assert len(site.collect_documents(page)) == 1
    assert len(seen) == 2 and not site.list_is_whole()


def test_a_late_answer_never_lets_a_document_read_as_gone(served, page, tmp_path, monkeypatch):
    give(served, 1, document(11), document(12, name="B"))
    one, _ = site.collect_documents(page)
    assert site.list_is_whole()
    monkeypatch.setattr(site, "DRAWN_MS", 1500)
    served.files.pop(address(11))
    both = served.contracts[contract_id(1)]
    answers = [both[1:], both]
    served.contracts[contract_id(1)] = lambda here: (
        answers.pop(0) if len(answers) > 1 else answers[0])
    served.pages["/zz/" + contract_id(1)] = LATE % 700
    assert take(page, tmp_path, one) is not site.NOT_LISTED
    assert not site.list_is_whole()


@pytest.mark.parametrize("where", ["contract", "activities"])
def test_a_page_that_freezes_before_its_list_came_is_given_up_on(served, page, monkeypatch, where):
    monkeypatch.setattr(site, "LOOK_MS", 1000, raising=False)
    monkeypatch.setattr(site, "LOAD_MS", 3000)
    monkeypatch.setattr(site, "ANSWER_MS", 1500)
    give(served, 1, document(11))
    stuck = "<h1>x</h1><script>setTimeout(() => { for (;;) {} }, 300)</script>"
    if where == "contract":
        served.pages["/zz/" + contract_id(1)] = stuck
        assert skipped(served, page) == {"page_not_readable": 1}
    else:
        served.pages["/user/account/activities.html"] = stuck
        stops(page, "page_not_readable")


def test_a_redirect_to_the_same_id_on_another_host_is_not_followed(served, page, monkeypatch):
    give(served, 1, document(11))
    monkeypatch.setattr(site, "CONTRACT_HOST_RE", re.compile(
        "|".join(re.escape(u.split("//")[1]) for u in (served.product, served.portal))))
    served.pages["/zz/" + contract_id(1)] = ("redirect", "%s/yy/%s" % (
        served.portal, contract_id(1)))
    assert skipped(served, page) == {"another_contract": 1}
    assert served.count("/yy/") == 0


def test_a_code_asked_for_by_one_contract_opens_no_more_of_them(served, page):
    for n in (1, 2, 3):
        give(served, n, document(n * 10 + 1))
    served.pages["/zz/" + contract_id(2)] = "<p>Bitte Code eingeben</p>"
    assert skipped(served, page) == {"code_requested": 1, "not_opened_after_code": 1}
    assert site.facts()["rows"]["taken"] == 1
    assert served.count(contract_id(3)) == 0


def test_a_redirected_contract_that_asks_for_a_code_is_not_read(served, page):
    """Its list of documents is answered all the same."""
    for n in (1, 2, 3):
        give(served, n, document(n * 10 + 1))
    served.pages["/zz/" + contract_id(2)] = ("redirect", "/yy/" + contract_id(2))
    served.pages["/yy/" + contract_id(2)] = "<p>Bitte Code eingeben</p>" + CONTRACT_PAGE
    assert skipped(served, page) == {"code_requested": 1, "not_opened_after_code": 1}
    assert site.facts()["rows"]["taken"] == 1
    assert served.count(contract_id(3)) == 0


def test_a_page_that_renames_itself_to_an_action_is_not_read(served, page):
    give(served, 1, document(11))
    served.pages["/zz/" + contract_id(1)] = (
        "<script>history.pushState(0, '', '?confirm=1');"
        "fetch(location.pathname + '/documents')</script>")
    assert skipped(served, page) == {"names_an_action": 1}
    assert site.facts()["rows"]["taken"] == 0


# -- each page load is checked before it is asked -----------------------------------

@pytest.mark.parametrize("how", ["redirect", "script", "refresh"])
def test_a_page_that_sends_the_tab_off_check24_never_reaches_the_other_site(served, page, how):
    give(served, 1, document(11))
    where = served.other + "/elsewhere"
    served.pages["/zz/" + contract_id(1)] = {
        "redirect": ("redirect", where), "script": "<script>location = '%s'</script>" % where,
        "refresh": '<meta http-equiv="refresh" content="0;url=%s">' % where}[how]
    assert skipped(served, page) == {"left_check24": 1}
    assert served.elsewhere == []


def test_only_the_two_kinds_of_page_are_ever_asked(served, page):
    """A link of any other shape is not opened, whatever its words are, and
    nor is one a contract's page redirects to."""
    good = served.product + "/zz/" + contract_id(1)
    others = [served.portal + "/go", served.portal + "/zz/" + contract_id(1), good + "/x", good + "/",
              served.product + "/zzz/" + contract_id(1), served.product + "/zz/1" + contract_id(1),
              served.product + "/zz/abcdefghiabcdefghi", good + "?next=1", good + "#x",
              good + "?zzzzzzzz=1&yyyyyyyy=1", good + "?zzzzzzzz=abc", served.portal + "/"]
    served.activities += [activity(n, link=link) for n, link in enumerate(others, 10)]
    give(served, 2)
    served.pages["/zz/" + contract_id(2)] = ("redirect", served.product + "/zz/ablauf")
    assert skipped(served, page) == {"another_address": len(others) + 1}
    assert [p for p in served.asked if "api" not in p and p != "/start"] == [
        "/user/account/activities.html", "/zz/" + contract_id(2) + "?zzzzzzzz=1"]


def test_a_contract_is_opened_with_the_query_its_activity_gives(served, page):
    give(served, 1, document(11))
    link = "/zz/" + contract_id(1) + "?zzzzzzzz=1&zzzzzzzzz=&zzzzzz_holding_session_id=9"
    served.activities[0]["link"]["link"] = served.product + link
    assert len(site.collect_documents(page)) == 1 and site.list_is_whole()
    assert link in served.asked


def test_a_redirect_to_the_same_contract_is_followed(served, page):
    give(served, 1, document(11))
    here = "/zz/" + contract_id(1)
    served.pages[here] = ("redirect", "/yy/" + contract_id(1))
    assert len(site.collect_documents(page)) == 1 and site.list_is_whole()


@pytest.mark.parametrize("how", ["redirect", "script", "address"])
def test_a_contract_that_turns_into_another_one_is_not_read(served, page, how):
    """Its documents would be filed under the first one's product."""
    give(served, 1, document(11))
    give(served, 2, document(21), label="Handytarif", key="mobile")
    where = "/zz/" + contract_id(2)
    served.pages["/zz/" + contract_id(1)] = {
        "redirect": ("redirect", where), "script": "<script>location = '%s'</script>" % where,
        "address": "<script>history.replaceState(0, '', '%s');fetch('%s/documents')</script>"
                   % (where, where)}[how]
    got = site.collect_documents(page)
    assert [d["account"] for d in got] == ["Handytarif " + contract_id(2)[-4:].upper()]
    assert site.facts()["skipped"] == {"another_contract": 1} and not site.list_is_whole()


def test_a_redirect_to_an_action_or_a_form_sent_on_is_never_asked(served, page):
    give(served, 1)
    give(served, 2)
    served.pages["/zz/" + contract_id(1)] = ("redirect", "/vertrag/kuendigen")
    served.pages["/zz/" + contract_id(2)] = (
        "<form id=f method=post action='/x'></form><script>f.submit()</script>")
    assert skipped(served, page) == {"names_an_action": 1, "not_a_plain_load": 1}
    assert served.count("kuendigen") == 0 and served.posts == []


def test_a_link_that_names_an_action_is_never_opened(served, page):
    served.activities += [activity(1, link=served.product + "/vertrag/kuendigen/123abc456"),
                          activity(2, link=served.product + "/zz/123abc456?do=cancelContract")]
    assert skipped(served, page) == {"names_an_action": 2}
    assert served.count("123abc456") == 0


# -- the list of activities -----------------------------------------------------------

def stops(page, guard, kind=None):
    with pytest.raises(kind or site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == guard


@pytest.mark.parametrize("body", [[], {"items": []}, {"activities": {"a": 1}}, {"activities": None}])
def test_activities_of_another_shape_stop_the_list(served, page, body):
    served.body = body
    stops(page, "activities_shape_not_known")


def test_activities_sent_to_a_sign_in_are_signed_out(served, page):
    served.pages["/user/account/activities.html"] = ("redirect", served.other + "/login")
    stops(page, "activities_sent_elsewhere", site.SessionExpired)
    served.pages["/user/account/activities.html"] = ("redirect", "/login")
    stops(page, "activities_sent_elsewhere", site.SessionExpired)
    assert served.count("/login") == 0
    # One nothing is known of is not called a sign-out, and its shape is told.
    served.pages["/user/account/activities.html"] = ("redirect", "/konto/start")
    stops(page, "activities_did_not_open")
    assert site.facts()["activities_page"]["path_length"] == [5, 5]
    served.pages["/user/account/activities.html"] = "<input type=password>"
    stops(page, "activities_sign_in", site.SessionExpired)
    assert served.elsewhere == [] and served.count("/konto") == 0


@pytest.mark.parametrize("status, guard", [
    (401, "activities_refused"), (403, "activities_refused"), (429, "rate_limit"),
    (500, "activities_not_a_list")])
def test_activities_that_are_refused_stop_the_list(served, page, status, guard):
    served.status["/zz/api/activities"] = status
    stops(page, guard)


@pytest.mark.parametrize("path", ["/user/account/activities.html", "/zz/" + contract_id(1)])
def test_a_page_answered_with_a_429_stops_the_run(served, page, path):
    give(served, 1)
    give(served, 2, document(21))
    served.status[path] = 429
    stops(page, "rate_limit")
    assert served.count(contract_id(2)) == 0


def test_a_page_that_asks_for_no_list_stops(served, page):
    served.pages["/user/account/activities.html"] = "<h1>x</h1>"
    stops(page, "activities_not_answered")


def test_contracts_that_each_ask_for_a_sign_in_say_so(served, page):
    give(served, 1)
    served.pages["/zz/" + contract_id(1)] = ("redirect", served.other + "/login")
    stops(page, "contracts_sign_in", site.SessionExpired)


@pytest.mark.parametrize("html, guard", [("<input type=password>", "signed_out"),
                                         ("<p>Bitte Code eingeben</p>", "challenge_shown")])
def test_nothing_is_opened_while_the_persons_tab_asks_for_a_sign_in(served, page, html, guard):
    page.set_content(html)
    before = len(served.asked)
    stops(page, guard)
    assert len(served.asked) == before


# -- telling documents apart -------------------------------------------------------------

def test_rows_that_cannot_be_told_apart_are_left_and_counted(served, page):
    give(served, 1, document(11), document(12), document(13, name="A"),
         document(14, name="B", path=address(13)), document(15, name="C"))
    assert [d["title"] for d in site.collect_documents(page)] == ["C"]
    rows = site.facts()["rows"]
    assert rows["same_rows"] == 2 and rows["address_shared"] == 2 and rows["taken"] == 1
    assert site.passed_over()["alike"] == 4 and not site.list_is_whole()


def test_one_address_in_two_contracts_is_taken_for_neither(served, page):
    give(served, 1, document(11))
    give(served, 2, document(11))
    assert site.collect_documents(page) == []
    assert site.facts()["rows"]["address_shared"] == 2


@pytest.mark.parametrize("dropped", ["name", "day"])
@pytest.mark.parametrize("where", ["one", "two"])
def test_an_address_a_row_not_taken_gives_too_is_taken_for_neither(served, page, dropped, where):
    """The row without a title or a date is left, and the other one with its
    address may be that row's PDF, in the same contract or another."""
    bare = document(12, path=address(11), **{dropped: ""})
    give(served, 1, document(11), *([bare] if where == "one" else []), date="")
    if where == "two":
        give(served, 2, bare, date="")
    assert site.collect_documents(page) == []
    assert site.facts()["rows"]["address_shared"] == 1 and not site.list_is_whole()


def test_a_contract_read_again_weighs_the_rows_not_taken_too(served, page, tmp_path):
    give(served, 1, document(11), document(12, name="C"))
    give(served, 2, document(21, name=""), document(22, name="B"))
    one = site.collect_documents(page)[0]
    served.files.pop(address(11))
    # Its address is now the one the other contract's row without a title has.
    served.contracts[contract_id(1)] = [document(11, path=address(21)), document(12, name="C")]
    assert take(page, tmp_path, one) == site.NOT_SHOWN
    assert not list(tmp_path.glob("*"))


def test_a_contract_is_known_by_its_own_id_and_not_by_the_way_to_it(served, page):
    give(served, 1, document(11))
    before = site.collect_documents(page)
    served.activities[0]["link"]["link"] = "%s/yy/%s" % (served.product, contract_id(1))
    assert site.collect_documents(page) == before
    served.activities.append(activity(2, link="%s/zz/%s" % (served.product, contract_id(1))))
    assert site.collect_documents(page) == before and site.list_is_whole()


def test_the_same_row_in_two_contracts_is_two_documents(served, page):
    give(served, 1, document(11))
    give(served, 2, document(21))
    one, two = site.collect_documents(page)
    assert one["title"] == two["title"] and one["document_id"] != two["document_id"]


def test_a_document_keeps_its_id_when_only_its_address_changes(served, page):
    give(served, 1, document(11))
    before = site.collect_documents(page)
    served.contracts[contract_id(1)] = [document(11, sign=77)]
    assert site.collect_documents(page) == before


@pytest.mark.parametrize("path, why", [
    ("https://evil.test/ajax/zzzzzzz/document/%064x/%032x/1" % (1, 1), "not_check24"),
    ("PORTAL/ajax/zzzzzzz/document/%064x/%032x/1" % (1, 1), "another_host"),
    ("/ajax/zzzzzzz/cancel/%064x/%032x/1" % (1, 1), "another_path"),
    ("/ajax/zzzzzzz/document/%064x/%032x/1?x=1" % (1, 1), "with_a_query"), ("", "missing"),
    ("/ajax/zzzzzzz/document/../../../logout", "another_path"),
])
def test_an_address_that_is_not_a_documents_is_never_taken(served, page, path, why):
    row = dict(document(11), download_url=path.replace("PORTAL", served.portal))
    give(served, 1, row, document(12))
    assert len(site.collect_documents(page)) == 1
    assert site.facts()["addresses"] == {why: 1}
    assert site.facts()["rows"]["address_not_known"] == 1 and not site.list_is_whole()


def test_the_date_is_the_documents_and_otherwise_the_activitys(served, page):
    give(served, 1, document(11, day="2026-03-31T00:00:00+02:00"),
         document(12, day="1.4.2026, 10:00"), document(13, day="gestern"),
         document(14, day="2026-13-45"))
    assert [d["date"] for d in site.collect_documents(page)] == [
        "2026-03-31", "2026-04-01", "2026-02-01", "2026-02-01"]
    served.activities[0]["date"] = "gestern"
    assert len(site.collect_documents(page)) == 2 and not site.list_is_whole()
    assert site.facts()["rows"]["no_date"] == 2


def test_a_period_filters_what_is_taken(served, page):
    give(served, 1, document(11), document(12, day="2025-03-31 00:00:00"))
    got = site.collect_documents(page, keep=lambda d: d.startswith("2025"))
    assert [d["date"] for d in got] == ["2025-03-31"]


# -- one document -----------------------------------------------------------------------------

def take(page, tmp_path, got, name="one.pdf"):
    return site.download_document(page, got["title"], got["date"], tmp_path / name,
                                  document_id=got["document_id"])


def test_a_document_is_asked_for_once_at_its_own_address_and_saved(served, page, tmp_path):
    give(served, 1, document(11), document(12, name="B"))
    served.files[address(12)] = _pdf(300)
    one, two = site.collect_documents(page)
    assert take(page, tmp_path, two) is True
    assert (tmp_path / "one.pdf").read_bytes() == _pdf(300)
    assert [p for p in served.asked if p.startswith("/ajax/")] == [address(12)]
    assert page.context.pages == [page]


@pytest.mark.parametrize("change", ["refused", "old"])
def test_an_address_that_no_longer_holds_is_read_again_from_its_own_contract(
        served, page, tmp_path, monkeypatch, change):
    give(served, 1, document(11))
    give(served, 2, document(21))
    one, two = site.collect_documents(page)
    del served.files[address(11)]
    served.files[address(11, 99)] = _pdf(300)
    served.contracts[contract_id(1)] = [document(11, sign=99)]
    if change == "old":
        monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    asked = served.count(contract_id(2))
    assert take(page, tmp_path, one) is True
    assert (tmp_path / "one.pdf").read_bytes() == _pdf(300)
    assert served.count(address(11)) == (0 if change == "old" else 1)
    assert served.count(contract_id(2)) == asked


def test_a_document_dated_by_its_activity_is_still_there_when_read_again(
        served, page, tmp_path, monkeypatch):
    give(served, 1, document(11, day="gestern"))
    one, = site.collect_documents(page)
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    assert take(page, tmp_path, one) is True


def test_a_document_refused_twice_fails_alone(served, page, tmp_path):
    give(served, 1, document(11), document(12, name="B"))
    del served.files[address(11)]
    one, two = site.collect_documents(page)
    assert take(page, tmp_path, one) is False
    assert site.facts()["downloads"]["refused_again_though_listed"] == 1
    assert take(page, tmp_path, two) is True


def test_documents_refused_one_after_another_stop_the_run(served, page, tmp_path):
    give(served, 1, *[document(n, name="D%d" % n) for n in range(11, 16)])
    served.files.clear()
    got = site.collect_documents(page)
    # One that failed on an earlier run does not count.
    assert site.download_document(page, "", "", tmp_path / "a.pdf", counts=False,
                                  document_id=got[0]["document_id"]) is False
    assert take(page, tmp_path, got[1]) is False
    assert take(page, tmp_path, got[2]) is False
    with pytest.raises(site.DownloadStopped) as stop:
        take(page, tmp_path, got[3])
    assert stop.value.guard == "documents_refused_in_a_row"


def test_a_contract_is_read_again_by_its_link_as_it_is_now(served, page, tmp_path, monkeypatch):
    """The recorded link carries an id of the session in its query."""
    give(served, 1, document(11))
    one, = site.collect_documents(page)
    served.activities[0]["link"]["link"] = "%s/zz/%s?zzzzzzzz=2" % (served.product, contract_id(1))
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    assert take(page, tmp_path, one) is True
    assert served.count(contract_id(1) + "?zzzzzzzz=1") == 1
    assert served.count(contract_id(1) + "?zzzzzzzz=2") == 1


def test_a_session_that_ended_while_documents_are_taken_stops_the_run(served, page, tmp_path):
    give(served, 1, document(11))
    one, = site.collect_documents(page)
    served.files.clear()
    served.status["/zz/api/activities"] = 401
    with pytest.raises(site.SessionExpired) as stop:
        take(page, tmp_path, one)
    assert stop.value.guard == "activities_refused"


def test_a_refusal_whose_contract_asks_for_a_sign_in_stops_the_run(served, page, tmp_path):
    give(served, 1, document(11))
    one, = site.collect_documents(page)
    del served.files[address(11)]
    served.pages["/zz/" + contract_id(1)] = ("redirect", served.other + "/login")
    with pytest.raises(site.SessionExpired):
        take(page, tmp_path, one)
    served.pages["/zz/" + contract_id(1)] = "<h1>something else</h1>"
    with pytest.raises(site.ListStopped) as stop:
        take(page, tmp_path, one)
    assert stop.value.guard == "contract_not_read_again"
    assert not list(tmp_path.glob("*.pdf"))


def test_a_document_the_contract_no_longer_lists_is_passed(served, page, tmp_path):
    give(served, 1, document(11), document(12, name="B"))
    one, two = site.collect_documents(page)
    del served.files[address(11)]
    served.contracts[contract_id(1)] = [document(12, name="B")]
    assert take(page, tmp_path, one) == site.NOT_LISTED


def test_a_document_put_in_anothers_place_is_listed_by_the_next_run(
        served, page, tmp_path, monkeypatch):
    """CHECK24 wrote the PDF anew between the list and the download, so its
    row has another time and another address."""
    give(served, 1, document(11))
    served.files.pop(address(11))
    asked = []

    def rows(here):
        asked.append(1)
        return [document(11) if len(asked) == 1 else document(12, day="2026-03-31 12:00:00")]
    served.contracts[contract_id(1)] = rows
    served.files[address(12)] = PDF
    app = run(tmp_path, monkeypatch, page, "--all", "--yes")
    with pytest.raises(ListNotRead):
        app.cmd_run("all")
    assert site.facts()["downloads"]["not_listed_before"] == 1
    site.reset()
    run(tmp_path, monkeypatch, page, "--all", "--yes").cmd_run("all")
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1


@pytest.mark.parametrize("change", ["next", "query", "alike"])
def test_a_contract_read_again_in_part_never_makes_a_document_gone(served, page, tmp_path, change):
    """What a list that is not whole does not hold is left for the next run,
    and the run no longer counts as one that read the whole list."""
    give(served, 1, document(11), document(12, name="B"))
    one, two = site.collect_documents(page)
    assert site.list_is_whole()
    served.files.pop(address(11))
    rows = [document(12, name="B")]
    if change == "alike":
        rows += [document(11), document(13)]
    served.contracts[contract_id(1)] = {"success": True, "data": rows, **(
        {"next": "x"} if change == "next" else {})}
    if change == "query":
        served.pages["/zz/" + contract_id(1)] = (
            "<script>fetch(location.pathname + '/documents?page=1')</script>")
    assert take(page, tmp_path, one) == site.NOT_SHOWN
    assert site._ROWS[one["document_id"]].address.endswith(address(11))
    assert not site.list_is_whole()
    assert take(page, tmp_path, two) is True


@pytest.mark.parametrize("body, kind", [
    (b"<html>no</html>", "application/pdf"), (PDF[:2000], "application/pdf"),
    (PDF, "application/json"), (PDF, "image/png")])
def test_an_answer_that_is_no_whole_pdf_is_not_saved(served, page, tmp_path, body, kind):
    give(served, 1, document(11))
    served.files[address(11)] = body
    served.kinds[address(11)] = kind
    one, = site.collect_documents(page)
    assert take(page, tmp_path, one) is False
    assert not list(tmp_path.glob("*"))


def test_a_redirect_of_a_document_is_never_followed(served, page, tmp_path):
    give(served, 1, document(11))
    one, = site.collect_documents(page)
    served.pages[address(11)] = ("redirect", served.other + "/elsewhere")
    assert take(page, tmp_path, one) is False
    assert served.elsewhere == []


def test_a_pause_asked_for_stops_and_a_file_there_is_never_written_over(served, page, tmp_path):
    give(served, 1, document(11))
    one, = site.collect_documents(page)
    (tmp_path / "there.pdf").write_bytes(b"mine")
    with pytest.raises(site.DownloadStopped) as stop:
        take(page, tmp_path, one, "there.pdf")
    assert stop.value.guard == "file_already_there"
    assert (tmp_path / "there.pdf").read_bytes() == b"mine"
    served.status[address(11)] = 429
    with pytest.raises(site.DownloadStopped) as stop:
        take(page, tmp_path, one)
    assert stop.value.guard == "rate_limit"


# -- whole runs ---------------------------------------------------------------------------------

def run(tmp_path, monkeypatch, page, *argv, owner="Dana Example"):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": owner, "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "",
        "document_types": json.loads((APP / "config.example.json").read_text())["document_types"],
        "default_start_date": "", "min_pdf_bytes": 2000, "max_path_length": 240,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5}), encoding="utf-8")
    app = app_mod.App(app_mod.build_parser().parse_args([*argv, "--config", str(cfg)]))
    app._cdp_mode, app._context = True, page.context
    monkeypatch.setattr(app_mod.App, "_delay", lambda self, factor=1.0: None)
    return app


def test_a_run_saves_through_delivery_as_it_is_signed(served, page, tmp_path, monkeypatch):
    strict = testkit.StrictDelivery().install(monkeypatch)
    give(served, 1, document(11))
    run(tmp_path, monkeypatch, page, "--all", "--yes").cmd_run("all")
    assert [call.name for call in strict.calls] == ["place"]
    assert strict.calls[0].arguments["data"] == PDF
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1


def test_a_run_files_each_kind_and_a_second_one_takes_nothing_again(served, page, tmp_path, monkeypatch):
    give(served, 1, document(11), document(12, name="Vertragsunterlagen"),
         document(13, name="Zorvex", text="Auftragsbestätigung"), document(14, name="Kreditvertrag"),
         document(15, name="Zorvex Quint", kind="zz"))
    app = run(tmp_path, monkeypatch, page, "--all", "--yes")
    app.cmd_run("all")
    out = tmp_path / "out"
    saved = sorted(str(p.relative_to(out)) for p in out.rglob("*.pdf"))
    assert [s.replace("\\", "/") for s in saved] == [
        "Kreditunterlagen/2026-03-31 CHECK24 Kreditvertrag.pdf",
        "Rechnungen/2026-03-31 CHECK24 Rechnung.pdf",
        "Sonstige Dokumente/2026-03-31 CHECK24 Zorvex Quint.pdf",
        "Vertragsunterlagen/2026-03-31 CHECK24 Vertragsbestaetigung.pdf",
        "Vertragsunterlagen/2026-03-31 CHECK24 Vertragsunterlagen.pdf"]
    assert listing.last(app) == listing.COMPLETE
    asked = served.count("/ajax/")
    again = run(tmp_path, monkeypatch, page, "--all", "--yes")
    again.cmd_run("all")
    assert served.count("/ajax/") == asked and again.stats["skipped_completed"] == 5


def test_a_run_that_passed_a_contract_over_saves_the_rest_and_ends_not_whole(
        served, page, tmp_path, monkeypatch, capsys):
    give(served, 1, document(11))
    served.activities += [activity(n, link=served.product + "/versicherung/zorvex%d.html" % n,
                                   key="insurance", label="Zorvex") for n in (2, 3)]
    app = run(tmp_path, monkeypatch, page, "--pilot")
    with pytest.raises(ListNotRead):
        app.cmd_pilot()
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1
    assert listing.last(app) == listing.STOPPED
    said = " ".join(capsys.readouterr().out.split())
    assert "2 activities were passed over" in said and "did not read the whole list" in said
    written, = (tmp_path / "out" / "Diagnostics").glob("failure-*.json")
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["step"] == "read every contract"
    # Every word of the app's own reaches the file as itself.
    extra = report["extra"]
    assert extra["skipped"] == {"another_address": 2}
    assert extra["each_skipped"] == [{
        "product": "insurance", "why": "another address", "times": 2, "on_site": True,
        "host_labels": 4, "host_length": 3, "path_fields": 2, "path_length": [12, 12],
        "path_holds": ["letters", "other"], "query_fields": 0, "query_length": [],
        "with_fragment": False, "names_an_action": False,
        "forms": {"host_form": True, "path_form": False, "query_form": True, "id_at": 0,
                  "path_ends_with_separator": False}}]
    assert extra["rows"]["taken"] == 1 and extra["downloads"] == {"whole_pdf": 1}
    text = written.read_text(encoding="utf-8")
    for word in ("Zorvex", "Quint", contract_id(1), "Rechnung", "127.0.0.1", "Strom"):
        assert word not in text, word


def test_every_word_of_the_facts_is_one_a_failure_file_keeps():
    """A word off PaperPull's list leaves a file as its shape, which would
    say nothing of which step failed."""
    from paperpull_core.words import shape_tree, words_for
    text = (APP / "check24_site.py").read_text(encoding="utf-8")
    words = set(re.findall(r'_count\("[a-z_]+", "([a-z0-9_]+)"', text))
    words |= set(re.findall(r'guard="([a-z0-9_]+)"', text)) | set(re.findall(r'return "([a-z]+_[a-z0-9_]+)"', text))
    words |= set(re.findall(r'_stop\([^)]*?"([a-z]+_[a-z_]+)"\)', text, re.S))
    words |= {w for w, _ in site._PRODUCTS} | set(site._SIGN_IN) | set(site._ROWS_LEFT)
    words |= set(re.findall(r'"([a-z][a-z0-9]*(?:_[a-z0-9]+)+)"', text))
    words |= {"each_skipped", "times", "other", "both", "numbers", "letters", "contracts_read_by_product", "not_whole", "addresses", "dates", "why",
              "named_by_the_activity", "not_named_by_the_activity", "json_answers", "path_fields",
              "document_answers", "page_known", "activities_page", "downloads", "answered_with_a_page",
              "sent_elsewhere", "not_there", "document_date_not_read", "activity_date_not_read"}
    kept = shape_tree({w: w for w in words}, words_for("CHECK24", site), full_list=True)
    assert {w: w for w in words} == kept


def test_diagnose_lists_and_downloads_nothing_and_names_no_one(served, page, tmp_path, monkeypatch):
    give(served, 1, document(11, name="Zorvex Quint"))
    served.activities.append(activity(2, link=served.other + "/partner"))
    app = run(tmp_path, monkeypatch, page, "--diagnose")
    app.cmd_diagnose()
    app.write_survey()
    assert served.count("/ajax/") == 0 and served.elsewhere == []
    files = sorted((tmp_path / "out" / "Diagnostics").glob("*.json"))
    assert len(files) == 2
    detailed = json.loads(files[0].read_text(encoding="utf-8"))
    assert detailed["collected"] == 1 and detailed["contracts"]["skipped"] == {"left_check24": 1}
    assert json.loads(files[1].read_text(encoding="utf-8"))["extra"]["skipped"] == {"left_check24": 1}
    for f in files:
        text = f.read_text(encoding="utf-8")
        assert "Zorvex" not in text and contract_id(1) not in text


def test_a_list_that_stops_writes_the_guard(served, page, tmp_path, monkeypatch):
    served.body = {"items": []}
    app = run(tmp_path, monkeypatch, page, "--discover")
    with pytest.raises(ListNotRead):
        app.cmd_discover()
    written, = (tmp_path / "out" / "Diagnostics").glob("failure-*.json")
    assert json.loads(written.read_text())["extra"]["activities_shape_not_known"] is True


def test_resume_reads_the_list_before_it_asks_for_a_document(served, page, tmp_path, monkeypatch):
    give(served, 1, document(11))
    run(tmp_path, monkeypatch, page, "--discover").cmd_discover()
    site.reset()
    app = run(tmp_path, monkeypatch, page, "--resume")
    app.cmd_resume()
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1


def pending_after_a_whole_list(served, page, tmp_path, monkeypatch):
    give(served, 1, document(11))
    give(served, 2, document(21, name="B"))
    run(tmp_path, monkeypatch, page, "--discover").cmd_discover()
    site.reset()
    app = run(tmp_path, monkeypatch, page, "--resume")
    assert listing.last(app) == listing.COMPLETE
    return app


def test_a_resume_whose_own_read_passed_a_pending_contract_over_is_not_finished(
        served, page, tmp_path, monkeypatch):
    app = pending_after_a_whole_list(served, page, tmp_path, monkeypatch)
    served.pages["/zz/" + contract_id(1)] = "<h1>x</h1>"
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1
    assert listing.last(app) == listing.STOPPED
    assert len(list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))) == 1


def test_a_resume_that_passed_over_a_contract_no_list_knew_is_not_finished(
        served, page, tmp_path, monkeypatch):
    """Nothing pending was on it, but what it holds was never listed."""
    app = pending_after_a_whole_list(served, page, tmp_path, monkeypatch)
    served.activities.append(activity(3, link=served.product + "/reise/zorvex.html"))
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 2
    assert listing.last(app) == listing.STOPPED


def test_a_resume_that_read_the_whole_list_is_finished(served, page, tmp_path, monkeypatch):
    app = pending_after_a_whole_list(served, page, tmp_path, monkeypatch)
    app.cmd_resume()
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 2
    assert listing.last(app) == listing.COMPLETE


def test_the_pilot_prints_what_the_file_name_uses(served, page, tmp_path, monkeypatch, capsys):
    give(served, 1, document(11, name="Rechnung Zorvex Quibble 4711"))
    run(tmp_path, monkeypatch, page, "--pilot").cmd_pilot()
    report = capsys.readouterr().out.split("PILOT RESULTS")[1]
    saved, = (tmp_path / "out").rglob("*.pdf")
    title = re.search(r"Title:  (.*)", report).group(1).strip()
    assert title and title in saved.name


def test_a_run_whose_contract_read_again_was_not_whole_ends_not_whole(
        served, page, tmp_path, monkeypatch):
    """The list was whole when it was read, and a document then refused."""
    give(served, 1, document(11), document(12, name="B"))
    served.files.pop(address(11))
    asked = []

    def rows(here):
        asked.append(1)
        data = [document(12, name="B")] + ([document(11)] if len(asked) == 1 else [])
        return {"success": True, "data": data, **({} if len(asked) == 1 else {"next": 1})}
    served.contracts[contract_id(1)] = rows
    app = run(tmp_path, monkeypatch, page, "--all", "--yes")
    with pytest.raises(ListNotRead):
        app.cmd_run("all")
    assert listing.last(app) == listing.STOPPED
    assert not [r for r in app.progress.data.values() if r.get("state") == "No Longer Listed"]


@pytest.mark.parametrize("how", ["elsewhere", "action"])
def test_the_page_opened_for_a_document_is_checked_like_every_other(
        served, page, tmp_path, monkeypatch, how):
    """The person's tab was closed, so the run opens the site in its own. A
    sign-in on another site is refused before it is asked, while that page
    is open too."""
    where = {"elsewhere": served.other + "/login?x=1", "action": "/vertrag/kuendigen"}[how]
    served.pages["/start"] = served.pages["/user/account/activities.html"] = ("redirect", where)
    monkeypatch.setitem(site.URLS, "login", served.portal + "/start")
    page.goto("about:blank")
    app = run(tmp_path, monkeypatch, page, "--resume")
    with pytest.raises(SystemExit):
        app._on_its_site()
    assert served.elsewhere == [] and served.count("kuendigen") == 0


def test_a_tab_the_run_leaves_open_is_still_checked(served, page, tmp_path, monkeypatch):
    served.pages["/user/account/activities.html"] = "<h1>x</h1>"
    page.goto("about:blank")
    app = run(tmp_path, monkeypatch, page, "--resume")
    own = app._on_its_site()
    assert tabs.is_own(own) and own.url == site.ACTIVITIES_URL
    own.evaluate("where => { location = where }", served.other + "/elsewhere")
    own.wait_for_timeout(500)
    assert served.elsewhere == []


def sends_on(tab, where):
    tab.evaluate("where => { setTimeout(() => { location = where }, 0) }", where)
    tab.wait_for_timeout(500)


def test_a_host_with_a_worker_of_its_own_is_refused_too(served, page):
    """The other site's own service worker, there from an earlier visit,
    would load its page with no request for the guard to hold. The page the
    worker fetches is what the other site would be asked for."""
    page.goto(served.other + "/worker")
    page.evaluate("async () => { await navigator.serviceWorker.register('/worker.js');"
                  " await navigator.serviceWorker.ready }")
    page.goto(served.portal + "/start")
    del served.elsewhere[:]
    served.pages["/user/account/activities.html"] = ("redirect", served.other + "/elsewhere")
    with pytest.raises(site.SessionExpired) as stop:
        site.collect_documents(page)
    assert stop.value.guard == "activities_sent_elsewhere"
    assert served.elsewhere == []


def test_a_tab_that_cannot_be_closed_is_left_blank_and_still_checked(served, page, monkeypatch):
    """Its loads are checked while it is asked to close, and afterwards."""
    give(served, 1, document(11))
    left = []

    def stays(tab):
        left.append(tab)
        assert tab.url.startswith(served.product)
        sends_on(tab, served.other + "/while")
        return False
    monkeypatch.setattr(site, "close_tab", stays)
    assert len(site.collect_documents(page)) == 1
    tab, = left
    assert tab.url == "about:blank"
    sends_on(tab, served.other + "/after")
    assert served.elsewhere == []


def test_the_runs_own_tab_is_closed_before_the_run_lets_go(served, page, tmp_path, monkeypatch):
    served.pages["/user/account/activities.html"] = "<h1>x</h1>"
    page.goto("about:blank")
    app = run(tmp_path, monkeypatch, page, "--resume")
    own = app._on_its_site()
    app.close()
    assert own.is_closed() and not page.is_closed()


def test_the_runs_own_tab_is_left_blank_when_it_is_the_only_one(served, page, tmp_path, monkeypatch):
    served.pages["/user/account/activities.html"] = "<h1>x</h1>"
    page.goto("about:blank")
    app = run(tmp_path, monkeypatch, page, "--resume")
    own = app._on_its_site()
    page.close()
    app.close()
    assert not own.is_closed() and own.url == "about:blank"


def test_login_leaves_the_page_it_opened_for_the_person(served, page, tmp_path, monkeypatch):
    served.pages["/user/account/activities.html"] = "<h1>x</h1>"
    page.goto("about:blank")
    run(tmp_path, monkeypatch, page, "--login").cmd_login()
    _, own = page.context.pages
    assert own.url == site.ACTIVITIES_URL


def test_a_429_on_the_page_opened_for_a_document_stops_the_run(
        served, page, tmp_path, monkeypatch, capsys):
    served.status["/user/account/activities.html"] = 429
    page.goto("about:blank")
    app = run(tmp_path, monkeypatch, page, "--resume")
    with pytest.raises(site.ListStopped) as stop:
        app._on_its_site()
    assert stop.value.guard == "rate_limit"
    app.close()
    # Login says it and ends.
    run(tmp_path, monkeypatch, page, "--login").cmd_login()
    assert "asked PaperPull to slow down" in capsys.readouterr().out


def test_with_no_tab_of_the_persons_on_the_site_the_runs_own_is_used(served, page, tmp_path, monkeypatch):
    give(served, 1, document(11))
    page.goto("about:blank")
    monkeypatch.setitem(site.URLS, "login", served.portal + "/start")
    app = run(tmp_path, monkeypatch, page, "--pilot")
    app.cmd_pilot()
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1
    assert page.url == "about:blank"


# -- the addresses, with the app's own check of a host ------------------------------------------

@pytest.mark.parametrize("url", [
    "https://kundenbereich.check24.de/", REAL_ACTIVITIES_URL,
    "https://kundenbereich.check24.de/zz/api/activities",
    "https://zzzzzzzzz.check24.de/zz/123abc45defghi6jk7?zz=1",
    "https://zzzzzzzzz.check24.de/zz/123abc45defghi6jk7/documents",
    "https://zzzzzzzzz.check24.de/ajax/zzzzzzz/document/%064x/%032x/1700000000" % (5, 6)])
def test_no_signed_in_page_counts_as_a_sign_in_or_an_action(url):
    """Record stops reading at an address of a sign-in (#350), so none of the
    pages and calls the recording shows may look like one."""
    assert REAL_IS_SAFE_URL(url) and not sign_in_address(url) and not site.names_an_action(url)


@pytest.mark.parametrize("url", [
    "https://a.check24.de/vertrag/kuendigen", "https://a.check24.de/k%C3%BCndigung/1",
    "https://a.check24.de/x?action=cancel", "https://a.check24.de/x#/widerruf",
    "https://a.check24.de/tarif/wechseln", "https://a.check24.de/cancelContract",
    "https://a.check24.de/changeTariff", "https://a.check24.de/logout", "https://a.check24.de/pay/1",
    "https://a.check24.de/vertragskuendigung", "https://a.check24.de/x/Vertragsk%C3%BCndigung",
    "https://a.check24.de/tarifwechsel", "https://a.check24.de/x?do=sofortstornieren",
    "https://a.check24.de/bestellen", "https://a.check24.de/zahlungsart/aendern"])
def test_an_address_of_an_action_is_known_by_its_words(url):
    assert site.names_an_action(url)
    assert site._refused_load(url) == "names_an_action"


def test_only_a_contracts_own_page_is_one(monkeypatch):
    page = "https://zzzzzzzzz.check24.de/zz/123abc45defghi6jk7"
    assert site.contract_of(page + "?a=1") == "zzzzzzzzz.check24.de/zz/123abc45defghi6jk7"
    for url in ("", "?zzzzzzzz=1&zzzzzzzzz=&zzzzzz_holding_session_id=9"):
        assert site._refused_load(page + url) == ""
    assert site._refused_load(site.ACTIVITIES_URL) == ""
    assert site._refused_load(page, "POST") == "not_a_plain_load"
    assert site._refused_load(page, asked="zzzzzzzzz.check24.de/123abc45defghi6jk8") == "another_contract"
    for url in (page + "/", page + "?a=1", page + "#a", site.URLS["login"], site.URLS["home"],
                site.ACTIVITIES_URL + "?a=1", page.replace("//zz", "//z")):
        assert site._refused_load(url) == "another_address", url
    for url in (page + "/documents", page + "/", "https://zzzzzzzzz.check24.de/zz/overview",
                "https://zzzzz.check24.de/zz/123abc45defghi6jk7",
                "https://zzzzzzzzz.a.check24.de/zz/123abc45defghi6jk7",
                "https://zzzzzzzzz.check24.com/zz/123abc45defghi6jk7", "http" + page[5:],
                "https://zzzzzzzzz.check24.de/123abc45defghi6jk7"):
        assert site.contract_of(url) == "", url


def test_the_pilot_steps_name_columns_the_index_has():
    readme = (APP / "README.md").read_text(encoding="utf-8")
    step = readme.split("4. Then run **Try the newest few first**")[1].split("\n5. ")[0]
    named = set(re.findall(r"`([^`]+)`", step)) - {"CHECK24 Document Index.csv"}
    assert named and named <= set(storage.DOCUMENT_INDEX_COLUMNS)


# -- what a failure file says of a link passed over (#290) ----------------------------------------

def mock_activity_pages(monkeypatch, activities, documents, statuses=None, redirects=None):
    answers = {REAL_ACTIVITIES_URL: (
        "https://kundenbereich.check24.de/zz/api/activities", {"activities": activities})}
    for link, rows in documents.items():
        body = rows if isinstance(rows, dict) else {"success": True, "data": rows}
        answers[link] = (link.split("?", 1)[0].rstrip("/") + "/documents", body)

    page = Mock()
    session = page.context.new_cdp_session.return_value
    session.send.return_value = {"frameTree": {"frame": {"id": "main"}}}
    page.wait_for_function.return_value.json_value.return_value = "rows"
    page.locator.return_value.inner_text.return_value = ""
    visited = []

    def goto(url, **_):
        if url != "about:blank":
            paused = session.on.call_args.args[1]
            loads = (url, redirects[url]) if redirects and url in redirects else (url,)
            for url in loads:
                paused({"requestId": "page", "frameId": "main", "request": {"url": url, "method": "GET"}})
                if session.send.call_args.args[0] != "Fetch.continueRequest":
                    return
                visited.append(url)
            where, body = answers[url]
            request = SimpleNamespace(method="GET", url=where)
            response = SimpleNamespace(url=where, request=request, status=(statuses or {}).get(url, 200),
                                       headers={"content-type": "application/json"},
                                       body=lambda: json.dumps(body).encode())
            listeners = dict(call.args for call in page.on.call_args_list)
            for event, value in (("request", request), ("response", response), ("requestfinished", request)):
                listeners[event](value)
        page.url = url

    page.goto.side_effect = goto
    monkeypatch.setattr(tabs, "is_own", lambda candidate: candidate is page)
    return page, visited


@pytest.mark.parametrize("end", ["", "/"])
def test_activity_links_open_travel_and_energy_contracts_on_their_own_hosts(monkeypatch, end):
    """The activity and document answers are made up, with the reported link shapes."""
    host = "https://zzzzzzzzz.check24.de"
    path = "/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    travel, redirected = host + "/zz" + path + end, host + path + end + "?zzzzzzz=7"
    energy = "https://zzzzzzzzzzzzz.zzzz.check24.de/zzzzz/%08d/zzzzzzz"
    energy_links = [energy % n for n in range(2, 6)]
    insurance = ("https://zzz.check24.de/zzzzzzzzzz/zzz/zorvex-%05d"
                 "?zzz=1&xxxx=1&yyyy=1&zzzzzzzzzzzz=change&zzzzzzzz=1&xxxxx=1")
    activities = [activity(1, link=travel, key="travel", label="Reise")]
    activities += [activity(n, link=energy % n, zzzData={"orderId": "%08d" % n})
                   for n in range(2, 6)]
    activities += [activity(n, link=insurance % n, key="insurance") for n in (6, 7)]
    activities += [
        activity(8, link=("https://zzzzzzzz.check24.de/zzzzzzzzzzzzz"
                          "?zzzzzz=56781234&zzzzzzzzzzzz=quilled"),
                 key="internet"),
        activity(9, link=("https://zzzzzzzz.check24.de/zzzzzzzzzzzzz/zzzzzz"
                          "?zzzzzzzzzz=zx90000&zzzzzzzzzzzz=quilled"),
                 key="internet")]
    page, visited = mock_activity_pages(
        monkeypatch, activities,
        {link: [document(n)] for n, link in enumerate([redirected, *energy_links], 1)},
        redirects={travel: redirected})
    rows = site.collect_documents(page)
    assert visited == [REAL_ACTIVITIES_URL, travel, redirected, *energy_links]
    assert len(rows) == len({row["document_id"] for row in rows}) == 5
    assert {row["account"] for row in rows} == {
        "Reise " + contract_id(1)[-4:].upper(), "Strom 0002", "Strom 0003", "Strom 0004", "Strom 0005"}
    facts = site.facts()
    assert facts["contracts"]["named_by_the_activity"] == 5
    activity_paths, _ = page.wait_for_function.call_args_list[0].kwargs["arg"]
    assert all(re.fullmatch(activity_paths, site._path(link)) for link in [travel, *energy_links])
    assert facts["skipped"] == {"names_an_action": 2, "another_address": 2}
    refused, internet, other_internet = facts["each_skipped"]
    assert refused["times"] == 2
    assert refused["forms"]["action_in"] == "query value"
    assert refused["forms"]["action_list"] == "whole words" and refused["forms"]["action_entry"] == 5
    assert internet["query_value_holds"] == ["numbers", "letters"]
    assert other_internet["query_value_holds"] == ["both", "letters"]
    assert not site.list_is_whole()


@pytest.mark.parametrize("end", ["", "/"])
def test_a_travel_redirect_keeps_the_host_route_and_contract(end):
    host = "https://zzzzzzzzz.check24.de"
    path = "/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1) + end
    asked = site._route_of(site.contract_of(host + "/zz" + path))
    redirect = host + path + "?zzzzzzz=7"
    assert site._refused_load(redirect, asked=asked) == ""
    assert site._refused_load(redirect) == "another_address"
    assert site._refused_load(redirect, asked=site.contract_of(redirect)) == "another_contract"
    assert site._refused_load(redirect, "POST", asked) == "not_a_plain_load"
    assert site._refused_load(redirect.replace(".de/", ".de.other.test/"), asked=asked) == "left_check24"
    for link in (redirect.replace("//zz", "//yy"), redirect.replace("/zzzz/", "/yyyy/"),
                 redirect.replace(contract_id(1), contract_id(2))):
        assert site._refused_load(link, asked=asked) == "another_contract"
    for suffix in ("", "?zzzzzzz=77", "?zzzzzzz=7&yyyyyyy=1", "?zzzzzzz=7#other"):
        assert site._refused_load(host + path + suffix, asked=asked) == "another_address"
    for query in ("orderId=7", "zzzzzzz=cancel", "zzzzzzz=change"):
        assert site._refused_load(host + path + "?" + query, asked=asked) == "names_an_action"


def test_one_slash_at_the_end_of_a_travel_address_is_the_same_contract():
    travel = "https://zzzzzzzzz.check24.de/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    redirect = travel.replace("/zz/", "/", 1)
    energy = "https://zzzzzzzzzzzzz.zzzz.check24.de/zzzzz/12345678/zzzzzzz"
    query = "?zzzzzzz=7"
    for plain, slashed in ((travel, travel + "/"), (redirect + query, redirect + "/" + query)):
        contract = site.contract_of(plain)
        assert contract and not contract.endswith("/")
        assert site.contract_of(slashed) == contract
        assert site._id_of(contract) and site._key_of(site.contract_of(slashed)) == site._key_of(contract)
    # The link and the page it sends on to need not both have one.
    for asked in (travel, travel + "/"):
        for end in ("", "/"):
            assert site._refused_load(redirect + end + query,
                                      asked=site._route_of(site.contract_of(asked))) == ""
    asked = site._route_of(site.contract_of(travel))
    assert site.contract_of(energy)
    for link in (travel + "//", energy + "/", energy + "//", redirect + "//" + query, redirect + "/" + query + "/",
                 redirect + "/", redirect + "/?zzzzzz1=7", redirect + "/documents" + query):
        assert site.contract_of(link) == "", link
        assert site._refused_load(link, asked=asked) == "another_address", link


def test_an_energy_link_with_a_slash_at_its_end_is_not_opened_and_the_rest_is_read(monkeypatch):
    energy = "https://zzzzzzzzzzzzz.zzzz.check24.de/zzzzz/12345678/zzzzzzz/"
    travel = "https://zzzzzzzzz.check24.de/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1) + "/"
    page, visited = mock_activity_pages(
        monkeypatch, [activity(1, link=energy, label="Strom"), activity(2, link=travel, label="Reise")],
        {travel: [document(1)]})
    row, = site.collect_documents(page)
    assert row["account"] == "Reise " + contract_id(1)[-4:].upper()
    assert visited == [REAL_ACTIVITIES_URL, travel]
    assert site.facts()["skipped"] == {"another_address": 1} and not site.list_is_whole()
    note, = site.facts()["each_skipped"]
    assert note["forms"]["energy_host_form"] and not note["forms"]["energy_path_form"]
    assert note["forms"]["path_ends_with_separator"]


def test_a_failure_file_tells_a_slash_at_the_end_and_names_that_are_not_letters_only(tmp_path):
    """What the travel redirect's record in a tester's file did not tell."""
    class Tab:
        opened = False

    site.reset()
    try:
        path = "https://zzzzzzzzz.check24.de/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
        for product, link in (("Reise", path + "?zorvex1=7"), ("Strom", path + "//?quilled=7"),
                              ("Internet", path)):
            site._note_skipped(Tab(), activity(1, key="x", label=product), "another_address", link)
        written = failure.write_failure(str(tmp_path), "all", "read every contract",
                                        "some were passed over", provider="CHECK24", say=lambda *a: None,
                                        extra=site.facts())
        text = Path(written).read_text(encoding="utf-8")
        forms = [note["forms"] for note in json.loads(text)["extra"]["each_skipped"]]
        assert [form["path_ends_with_separator"] for form in forms] == [False, True, False]
        assert [form.get("query_names_letters") for form in forms] == [False, True, None]
        for private in ("zorvex", "quilled", contract_id(1)):
            assert private not in text
    finally:
        site.reset()


def test_a_document_shaped_address_with_an_action_is_left(monkeypatch):
    link = "https://zzzzzzzzz.check24.de/zz/" + contract_id(1)
    paths = [address(n).replace("zzzzzzz", word)
             for n, word in enumerate(("cancel", "change", "order"), 1)]
    page, _ = mock_activity_pages(
        monkeypatch, [activity(1, link=link)],
        {link: [document(n, name="Rechnung %d" % n, path=path)
                for n, path in enumerate(paths, 1)] + [document(4)]})
    rows = site.collect_documents(page)
    assert len(rows) == 1
    row, = rows
    assert site._ROWS[row["document_id"]].address == "https://zzzzzzzzz.check24.de" + address(4)
    assert site.facts()["addresses"]["names_an_action"] == 3
    assert site.facts()["rows"]["address_not_known"] == 3


def test_an_approval_verb_is_refused_for_a_redirect_and_a_document_route(monkeypatch):
    host = "https://zzzzzzzzz.check24.de"
    path = "/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    asked = site._route_of(site.contract_of(host + "/zz" + path))
    assert site._refused_load(host + path + "?approve=1", asked=asked) == "names_an_action"
    words = ("freigeben", "approve", "zustimmen", "genehmigen", "akzeptieren", "unterschreiben")
    for word in words:
        assert not site.is_safe_control(word + " PDF"), word
    link = host + "/zz/" + contract_id(1)
    paths = [address(n).replace("zzzzzzz", word) for n, word in enumerate(words, 1)]
    page, _ = mock_activity_pages(
        monkeypatch, [activity(1, link=link)],
        {link: [document(n, path=path) for n, path in enumerate(paths, 1)]})
    assert site.collect_documents(page) == []
    assert site.facts()["addresses"]["names_an_action"] == len(words)


def test_an_action_word_inside_an_opaque_id_or_signature_keeps_the_document(monkeypatch):
    link = "https://zzzzzzzzz.check24.de/zz/" + contract_id(1)
    path = "/ajax/zzzzzzz/document/%s/%s/1700000001" % ("1cancel".ljust(64, "0"),
                                                         "2storno".ljust(32, "0"))
    page, _ = mock_activity_pages(monkeypatch, [activity(1, link=link)],
                                  {link: [document(1, path=path)]})
    assert len(site.collect_documents(page)) == 1 and site.list_is_whole()


def test_an_energy_link_with_the_long_host_label_second_is_read(monkeypatch):
    link = "https://zzzz.zzzzzzzzzzzzz.check24.de/zzzzz/12345678/zzzzzzz"
    page, visited = mock_activity_pages(monkeypatch, [activity(1, link=link)], {link: [document(1)]})
    row, = site.collect_documents(page)
    assert row["account"] == "Strom 5678"
    assert visited == [REAL_ACTIVITIES_URL, link] and site.list_is_whole()


def test_short_and_deep_travel_links_to_one_contract_keep_its_document(monkeypatch):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(n, link=link, key="travel", label="Reise")
                  for n, link in enumerate((deep, short), 1)]
    document_row = document(1)
    page, visited = mock_activity_pages(monkeypatch, activities,
                                        {short: [document_row], deep: [document_row]})
    row, = site.collect_documents(page)
    assert visited == [REAL_ACTIVITIES_URL, deep, short] and site.list_is_whole()
    assert site._refused_load(short, asked=site._route_of(site.contract_of(deep))) == "another_contract"

    page, _ = mock_activity_pages(monkeypatch, activities[:1], {deep: [document_row]})
    deep_row, = site.collect_documents(page)
    # A deep route alone may answer with a different PDF with the same details.
    assert deep_row["document_id"] != row["document_id"]
    assert dict(deep_row, document_id=row["document_id"]) == row


@pytest.mark.parametrize("extra_pdf", [False, True])
def test_travel_keeps_the_short_routes_id_for_resume(monkeypatch, tmp_path, extra_pdf):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    short_activity = activity(1, link=short, key="travel", label="Reise")
    deep_activity = activity(1, link=deep, key="travel", label="Reise")
    page, _ = mock_activity_pages(monkeypatch, [short_activity], {short: [document(11)]})
    before, = site.collect_documents(page)
    assert before["document_id"] == "ad37fc61bb223981673898d23e972eb3"

    deep_rows = [document(11, sign=88)]
    if extra_pdf:
        deep_rows.insert(0, document(12))
    page, visited = mock_activity_pages(monkeypatch, [deep_activity, short_activity], {
        short: [document(11)], deep: deep_rows})
    site.reset()
    fetch = Mock(return_value=PDF)
    monkeypatch.setattr(site, "_fetch", fetch)
    assert take(page, tmp_path, before) is True
    fetch.assert_called_once_with(page, host + address(11))
    assert visited == [REAL_ACTIVITIES_URL, deep, short] and site.list_is_whole()
    assert len(site.shown()) == 1 + extra_pdf


@pytest.mark.parametrize("short_listed", [False, True])
def test_resume_does_not_take_a_deep_travel_pdf_for_a_missing_short_one(
        monkeypatch, tmp_path, short_listed):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(1, link=link, key="travel", label="Reise") for link in (short, deep)]
    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [document(11)], deep: [document(12)]})
    saved_short, saved_deep = site.collect_documents(page)

    page, _ = mock_activity_pages(monkeypatch, activities if short_listed else activities[1:],
                                  {short: [], deep: [document(12, sign=99)]})
    site.reset()
    fetch = Mock(return_value=_pdf(300))
    monkeypatch.setattr(site, "_fetch", fetch)
    assert take(page, tmp_path, saved_short) == site.NOT_LISTED
    fetch.assert_not_called()
    assert not (tmp_path / "one.pdf").exists()
    assert take(page, tmp_path, saved_deep) is True
    fetch.assert_called_once_with(page, host + address(12, 99))


@pytest.mark.parametrize("deep_first", [False, True])
def test_a_deep_description_does_not_hide_the_short_row_at_the_same_address(monkeypatch, deep_first):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    routes = [deep, short] if deep_first else [short, deep]
    activities = [activity(1, link=link, key="travel", label="Reise") for link in routes]
    page, _ = mock_activity_pages(monkeypatch, [activity(1, link=short, key="travel", label="Reise")],
                                  {short: [document(11, text="Rechnung")]})
    expected = site.collect_documents(page)

    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [document(11, text="Rechnung")], deep: [document(11, text="Unterlagen")]})
    assert site.collect_documents(page) == expected
    assert site.list_is_whole()


def test_a_deep_first_travel_list_uses_the_short_activity_date(monkeypatch):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(1, link=deep, key="travel", label="Reise", date="2026-05-01"),
                  activity(1, link=short, key="travel", label="Reise")]
    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [document(11, day=None)], deep: [document(11, day=None, sign=88)]})
    row, = site.collect_documents(page, keep=lambda day: day.startswith("2026-02-"))
    assert row["date"] == "2026-02-01"


def test_refresh_uses_the_first_sorted_short_link_when_the_original_is_gone(monkeypatch, tmp_path):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1) + "?zzzzzzzz="
    page, _ = mock_activity_pages(monkeypatch, [activity(1, link=short + "3")],
                                  {short + "3": [document(11)]})
    saved, = site.collect_documents(page)

    usable, refused = short + "1", short + "2"
    page, visited = mock_activity_pages(monkeypatch, [
        activity(1, link=refused), activity(1, link=usable)],
        {usable: [document(11, sign=99)], refused: []}, statuses={refused: 403})
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    fetch = Mock(return_value=PDF)
    monkeypatch.setattr(site, "_fetch", fetch)
    assert take(page, tmp_path, saved) is True
    assert visited == [REAL_ACTIVITIES_URL, usable]
    fetch.assert_called_once_with(page, host + address(11, 99))


@pytest.mark.parametrize("deep_first", [False, True])
@pytest.mark.parametrize("status, deep_answer", [(503, []), (200, {"success": True, "data": None})])
def test_a_bad_deep_travel_answer_leaves_the_short_route_usable(
        monkeypatch, tmp_path, deep_first, status, deep_answer):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    routes = [deep, short] if deep_first else [short, deep]
    activities = [activity(1, link=link, key="travel", label="Reise") for link in routes]
    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [document(11)], deep: [document(12)]})
    rows = site.collect_documents(page)
    assert len(rows) == 2 and site.list_is_whole()

    fresh = document(11, sign=99)
    page, visited = mock_activity_pages(monkeypatch, activities, {
        short: [fresh], deep: deep_answer}, statuses={deep: status})
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    fetch = Mock(return_value=PDF)
    monkeypatch.setattr(site, "_fetch", fetch)
    assert take(page, tmp_path, rows[routes.index(short)]) is True
    fetch.assert_called_once_with(page, host + fresh["download_url"])
    assert visited == [REAL_ACTIVITIES_URL, *routes]
    assert not site.list_is_whole()
    assert site.shown() == {row["document_id"] for row in rows}


def test_refresh_asks_for_sign_in_when_deep_travel_also_failed(monkeypatch, tmp_path):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(1, link=link, key="travel", label="Reise") for link in (deep, short)]
    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [document(11)], deep: [document(12)]})
    _, row = site.collect_documents(page)

    page, visited = mock_activity_pages(monkeypatch, activities, {short: [], deep: []},
                                        statuses={short: 403, deep: 503})
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    with pytest.raises(site.SessionExpired, match="Sign in again") as stop:
        take(page, tmp_path, row)
    assert stop.value.guard == "contract_sign_in"
    assert visited == [REAL_ACTIVITIES_URL, deep, short]
    page.context.request.get.assert_not_called()


def test_refresh_uses_the_short_travel_address_when_the_deep_one_has_expired(monkeypatch, tmp_path):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(1, link=link, key="travel", label="Reise") for link in (deep, short)]
    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [document(11)], deep: [document(11, sign=88)]})
    row, = site.collect_documents(page)

    fresh = document(11, sign=99)
    fresh_address = host + fresh["download_url"]
    page, visited = mock_activity_pages(monkeypatch, activities, {
        short: [fresh], deep: [document(11, sign=88)]})

    def get(url, **_):
        return SimpleNamespace(status=200 if url == fresh_address else 403,
                               headers={"content-type": "application/pdf"}, body=lambda: PDF,
                               dispose=Mock())

    page.context.request.get.side_effect = get
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    assert take(page, tmp_path, row) is True
    assert (tmp_path / "one.pdf").read_bytes() == PDF
    page.context.request.get.assert_called_once_with(fresh_address, max_redirects=0, timeout=60000)
    assert visited == [REAL_ACTIVITIES_URL, deep, short]


def test_travel_routes_keep_distinct_pdfs_with_identical_metadata(monkeypatch, tmp_path):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(1, link=link, key="travel", label="Reise") for link in (short, deep)]
    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [document(11)], deep: [document(12)]})
    rows = site.collect_documents(page)
    assert len({row["document_id"] for row in rows}) == 2
    assert site.list_is_whole()

    fetch = Mock(side_effect=[PDF, _pdf(300)])
    monkeypatch.setattr(site, "_fetch", fetch)
    assert take(page, tmp_path, rows[0], name="one.pdf") is True
    assert take(page, tmp_path, rows[1], name="two.pdf") is True
    assert [call.args[1] for call in fetch.call_args_list] == [
        host + address(11), host + address(12)]
    assert (tmp_path / "one.pdf").read_bytes() == PDF
    assert (tmp_path / "two.pdf").read_bytes() == _pdf(300)

    # The second PDF keeps its id within the run when the first one is gone.
    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [], deep: [document(12, sign=99)]})
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    fetch = Mock(return_value=PDF)
    monkeypatch.setattr(site, "_fetch", fetch)
    assert take(page, tmp_path, rows[1], name="three.pdf") is True
    fetch.assert_called_once_with(page, host + address(12, 99))


def test_an_empty_short_travel_route_does_not_hide_the_deep_routes_policy(monkeypatch):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(1, link=link, key="travel", label="Reise") for link in (short, deep)]
    policy = document(11, name="Versicherungsschein")
    page, visited = mock_activity_pages(monkeypatch, activities, {short: [], deep: [policy]})
    row, = site.collect_documents(page)
    assert row["title"] == policy["name"]
    assert visited == [REAL_ACTIVITIES_URL, short, deep] and site.list_is_whole()


def test_both_travel_routes_contribute_documents_and_refresh_together(monkeypatch, tmp_path):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(1, link=link, key="travel", label="Reise") for link in (short, deep)]
    invoice = document(11)
    terms = document(12, name="Vertragsunterlagen")
    policy = document(13, name="Versicherungsschein")
    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [invoice, terms], deep: [dict(terms, download_url=address(12, 88)), policy]})
    rows = site.collect_documents(page)
    assert [r["title"] for r in rows] == [invoice["name"], terms["name"], policy["name"]]
    assert site.list_is_whole()

    # The terms now appear only on the other route, at a new address.
    fresh = dict(terms, download_url=address(12, 99))
    page, visited = mock_activity_pages(monkeypatch, activities, {
        short: [invoice], deep: [fresh, policy]})
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    fetch = Mock(return_value=PDF)
    monkeypatch.setattr(site, "_fetch", fetch)
    path = tmp_path / "one.pdf"
    assert site.download_document(page, "", "", str(path), document_id=rows[1]["document_id"])
    fetch.assert_called_once_with(page, host + fresh["download_url"])
    assert path.read_bytes() == PDF
    assert visited == [REAL_ACTIVITIES_URL, short, deep] and site.list_is_whole()


def test_a_deep_travel_duplicate_leaves_the_short_routes_row(monkeypatch):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(1, link=link, key="travel", label="Reise") for link in (deep, short)]
    page, _ = mock_activity_pages(monkeypatch, activities[1:], {short: [document(11)]})
    expected = site.collect_documents(page)

    page, _ = mock_activity_pages(monkeypatch, activities, {
        short: [document(11)], deep: [document(11), document(11, sign=99)]})
    assert site.collect_documents(page) == expected
    assert site.facts()["rows"]["same_rows"] == 2
    assert not site.list_is_whole()


@pytest.mark.parametrize("short_rows, deep_rows", [
    ([document(11)], [document(12, path=address(11), name="Versicherungsschein")]),
    ([document(11), document(11, sign=99)], [document(11)]),
])
def test_ambiguous_travel_rows_are_left_even_when_another_route_lists_one(
        monkeypatch, short_rows, deep_rows):
    host = "https://zzzzzzzzz.check24.de"
    short = host + "/zz/" + contract_id(1)
    deep = host + "/zz/zzzzzzz/zzzz/zzzzzzz/" + contract_id(1)
    activities = [activity(1, link=link, key="travel", label="Reise") for link in (short, deep)]
    page, _ = mock_activity_pages(monkeypatch, activities, {short: short_rows, deep: deep_rows})
    assert site.collect_documents(page) == []
    assert not site.list_is_whole()


def test_an_energy_contract_looks_for_next_beyond_its_document_links(monkeypatch):
    link = "https://zzzz.zzzzzzzzzzzzz.check24.de/zzzzz/12345678/zzzzzzz"
    page, _ = mock_activity_pages(monkeypatch, [activity(1, link=link)], {link: [document(11)]})

    def drawn(script, *, arg, **kwargs):
        pattern, next_anywhere = arg
        return SimpleNamespace(json_value=lambda: (
            "paging" if re.search(pattern, address(11)) and next_anywhere else "rows"))

    page.wait_for_function.side_effect = drawn
    assert len(site.collect_documents(page)) == 1
    assert not site.list_is_whole()
    assert site.facts()["contracts"]["with_a_paging_control"] == 1


def test_an_energy_link_that_names_a_create_action_never_reaches_the_browser(monkeypatch):
    link = "https://zzzzzzzzzzzzz.zzzz.check24.de/zzzzz/12345678/anlegen"
    page, visited = mock_activity_pages(monkeypatch, [activity(1, link=link)], {link: [document(1)]})
    assert site.collect_documents(page) == []
    assert visited == [REAL_ACTIVITIES_URL]
    assert all(call.args[0] != link for call in page.goto.call_args_list)
    assert site.facts()["skipped"] == {"names_an_action": 1}


def test_a_new_contract_shape_is_only_opened_for_the_contract_requested():
    page = "https://zzzzzzzzzzzzz.zzzz.check24.de/zzzzz/12345678/zzzzzzz"
    asked = site._key_of(site.contract_of(page))
    assert asked and site._refused_load(page, asked=asked) == ""
    assert site._refused_load(page) == "another_address"
    for link in (page.replace(".zzzz.", ".yyyy."), page.replace("12345678", "12345679"),
                 page.replace("/zzzzzzz", "/yyyyyyy")):
        assert site._refused_load(link, asked=asked) == "another_contract"
    for link in (page.replace(".de/", ".com/"), page.replace(".de/", ".de.other.test/"),
                 page.replace(".de/", ".de:8443/"), "http" + page[5:]):
        assert site._refused_load(link, asked=asked) == "left_check24"
    assert site._refused_load(page.replace("/zzzzz/", "/login/"), asked=asked) == "sent_to_a_sign_in"
    assert site._refused_load(page, "POST", asked) == "not_a_plain_load"
    assert site._refused_load(page + "?zzzzzz=change", asked=asked) == "names_an_action"
    for suffix in ("?zzzzzzzz=1", "#zzzz", "/documents"):
        assert site._refused_load(page + suffix, asked=asked) == "another_address"


def test_a_failure_file_tells_the_missing_query_value_shapes(tmp_path):
    class Tab:
        opened = False

    site.reset()
    try:
        link = "https://zzzzzzzz.check24.de/zorvexquilled?vexorb=34700182&quillzorvexx=zx47"
        site._note_skipped(Tab(), activity(1, key="internet"), "another_address", link)
        path = failure.write_failure(str(tmp_path), "all", "read every contract",
                                     "some were passed over", provider="CHECK24",
                                     extra=site.facts(), say=lambda *a: None)
        text = Path(path).read_text(encoding="utf-8")
        (note,) = json.loads(text)["extra"]["each_skipped"]
        assert note["query_length"] == [6, 12]
        assert note["query_value_length"] == [8, 4]
        assert note["query_value_holds"] == ["numbers", "both"]
        for private in ("zorvexquilled", "vexorb", "34700182", "quillzorvexx", "zx47"):
            assert private not in text
    finally:
        site.reset()


def test_a_failure_file_tells_which_energy_address_form_failed(tmp_path):
    class Tab:
        opened = False

    site.reset()
    try:
        host, path = "https://zzzzzzzzzzzzz.zzzz.check24.de", "/zzzzz/87654321/zzzzzzz"
        other_host = "https://zzzz.zzzzzzzzzzzzz.check24.de"
        for n, link in enumerate((host + ":443" + path, other_host + path + "/"), 1):
            why = site._refused_load(link)
            assert why == "another_address"
            site._note_skipped(Tab(), activity(n), why, link)
        written = failure.write_failure(str(tmp_path), "all", "read every contract",
                                        "some were passed over", provider="CHECK24", say=lambda *a: None,
                                        extra=site.facts())
        text = Path(written).read_text(encoding="utf-8")
        notes = json.loads(text)["extra"]["each_skipped"]
        assert all(note["on_site"] for note in notes)
        assert "87654321" not in text and "zzzzzzzzzzzzz" not in text
        shapes = [note["forms"] for note in notes]
        assert [(form["energy_host_form"], form["energy_path_form"]) for form in shapes] == [
            (False, True), (True, False)]
    finally:
        site.reset()


def test_a_link_of_a_deeper_path_says_which_form_it_lacks():
    """The shapes a tester's failure file showed, made up again. Neither
    form is opened without a matching activity link."""
    deeper = site.address_shape("https://zzzzzzzzz.check24.de/zz/zzzzzzz/zzzz/zzzzzzz/123abc45defghi6jk7")
    assert deeper["forms"]["host_form"] and not deeper["forms"]["path_form"]
    assert deeper["forms"]["id_at"] == 5
    assert deeper["path_fields"] == 5 and deeper["query_fields"] == 0
    other_host = site.address_shape("https://zzzz.zzzzzzzzzzzzz.check24.de/zzzzz/12345678/zzzzzzz")
    assert not other_host["forms"]["host_form"] and other_host["forms"]["id_at"] == 0
    assert site._refused_load("https://zzzzzzzzz.check24.de/zz/zzzzzzz/zzzz/zzzzzzz/123abc45defghi6jk7"
                              ) == "another_address"
    assert site._refused_load("https://zzzz.zzzzzzzzzzzzz.check24.de/zzzzz/12345678/zzzzzzz"
                              ) == "another_address"


@pytest.mark.parametrize("url, where, which, entry", [
    ("https://a.check24.de/zz/zzz/vertrag/kuendigen", "path", "in a word", 1),
    ("https://a.check24.de/zz?do=cancelContract", "query value", "in a word", 3),
    ("https://a.check24.de/zz?end=1", "query name", "whole words", 8),
    ("https://a.check24.de/zz?x=1#/widerruf", "fragment", "in a word", 5),
    ("https://a.check24.de/zz/pay/1", "path", "whole words", 1)])
def test_a_link_that_names_an_action_says_which_list_and_where(url, where, which, entry):
    """Only the app's own list and the place come out, never the word."""
    shape = site.address_shape(url)
    assert shape["names_an_action"]
    forms = shape["forms"]
    assert (forms["action_in"], forms["action_list"], forms["action_entry"]) == (where, which, entry)
    assert site.names_an_action(url) and "action_in" not in site.address_shape(
        "https://a.check24.de/zz/1")["forms"]
    assert site._action_in(url)[1] == which


def test_a_failure_file_says_where_a_link_that_names_an_action_does_and_keeps_every_earlier_field(
        served, page, tmp_path, monkeypatch):
    """The file as it is written and read back. A contract's page that sends
    on to an action's address has the longest record, and none of its older
    fields may be pushed out by the new ones."""
    give(served, 1, document(11))
    give(served, 2)
    served.pages["/zz/" + contract_id(2)] = ("redirect", "/vertrag/zorvexquill?do=cancelContract")
    app = run(tmp_path, monkeypatch, page, "--pilot")
    with pytest.raises(ListNotRead):
        app.cmd_pilot()
    written, = (tmp_path / "out" / "Diagnostics").glob("failure-*.json")
    text = written.read_text(encoding="utf-8")
    (each,) = json.loads(text)["extra"]["each_skipped"]
    for earlier in ("product", "why", "times", "on_site", "host_labels", "host_length",
                    "path_fields", "path_length", "path_holds", "query_fields", "query_length",
                    "with_fragment", "names_an_action", "json_answers", "document_answers",
                    "page_known"):
        assert earlier in each, earlier
    assert each["why"] == "names an action" and each["times"] == 1
    forms = each["forms"]
    assert forms["host_form"] is True and forms["path_form"] is False
    assert forms["action_in"] == "query value" and forms["action_list"] == "in a word"
    assert forms["action_entry"] == 3 and forms["id_at"] == 0 and forms["query_form"] is False
    assert all(v is not None and "a" * 3 not in str(v) for v in forms.values())
    for private in ("zorvexquill", "cancelContract", "Zorvex", contract_id(2), contract_id(1),
                    "127.0.0.1", "kuendigen"):
        assert private.lower() not in text.lower(), private


def test_links_of_one_shape_with_different_action_words_are_one_entry_and_a_later_kind_still_shows(
        tmp_path):
    """Twenty-one links of one shape that name 21 different words of the
    app's lists must not fill every entry of the failure file. They are one,
    with the others counted, and a later skip for another reason has its own."""
    import glob
    site.reset()

    class Tab:
        opened = False

        def address(self):
            return ""

    for part in site._ACTION_PARTS[:21]:
        link = "https://abcdefghi.check24.de/zz/" + (part + "z" * 30)[:30]
        site._note_skipped(Tab(), {"product": {"key": "energy"}}, "names_an_action", link)
    site._note_skipped(Tab(), {"product": {"key": "energy"}}, "another_address",
                       "https://abcdefghi.check24.de/zz/zorvexquill0123456789abcd")
    failure.write_failure(str(tmp_path), "run", "read every contract", "some were passed over",
                          provider="CHECK24", extra=site.facts(), say=lambda *a: None)
    (path,) = glob.glob(str(tmp_path / "*.json"))
    text = open(path, encoding="utf-8").read()
    each = json.loads(text)["extra"]["each_skipped"]
    assert [e["why"] for e in each] == ["names an action", "another address"]
    assert each[0]["times"] == 21 and each[0]["other_forms"] == 20
    assert each[0]["forms"]["action_list"] == "in a word" and each[1]["forms"]["id_at"] == 0
    assert "zorvexquill" not in text.lower()
