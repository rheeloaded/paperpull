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
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfWriter

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import storage  # noqa: F401  binds this provider's AppSpec
import check24_docs as app_mod
import check24_site as site
from paperpull_core import browser as browser_launcher
from paperpull_core import listing, tabs, testkit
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
                self._json(here.body if here.body is not None else {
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
            self.end_headers()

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
    served.activities.append(activity(n, link="%s/zz/%s?a=1" % (served.product, contract_id(n)),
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
    served.pages["/zz/999xyz999xyz"] = "<h1>Another contract page, with no list</h1>"
    served.activities += [
        activity(2, link=served.product + "/reise/buchung.html", key="travel", label="Reise"),
        activity(3, link=served.product + "/zz/999xyz999xyz"),
        activity(4, link=None), activity(5, link=served.other + "/partner"), "not an activity"]
    give(served, 6, document(61))
    got = site.collect_documents(page)
    assert [d["document_id"] for d in got] and len(got) == 2
    assert site.facts()["skipped"] == {"another_page": 1, "no_documents_asked": 1, "no_link": 1,
                                       "left_check24": 1, "not_readable": 1}
    assert not site.list_is_whole()
    each = site.facts()["each_skipped"]
    assert each[0] == {"product": "travel", "why": "another page", "json_answers": 0,
                       "document_answers": 0, "path_fields": 2, "page_known": False}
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
    served.activities.append(activity(9, link="%s/zz/%s?b=2" % (served.product, contract_id(1))))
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


def test_a_code_asked_for_by_one_contract_opens_no_more_of_them(served, page):
    for n in (1, 2, 3):
        give(served, n, document(n * 10 + 1))
    served.pages["/zz/" + contract_id(2)] = "<p>Bitte Code eingeben</p>"
    assert skipped(served, page) == {"code_requested": 1, "not_opened_after_code": 1}
    assert site.facts()["rows"]["taken"] == 1
    assert served.count(contract_id(3)) == 0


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


def test_a_redirect_inside_check24_is_followed_to_the_contract(served, page):
    give(served, 1, document(11))
    served.pages["/go"] = ("redirect", served.product + "/zz/" + contract_id(1) + "?s=1")
    served.activities[0]["link"]["link"] = served.portal + "/go"
    assert len(site.collect_documents(page)) == 1 and site.list_is_whole()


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
    served.pages["/login"] = "<input type=password>"
    stops(page, "activities_sign_in", site.SessionExpired)
    assert served.elsewhere == []


@pytest.mark.parametrize("status, guard", [
    (401, "activities_refused"), (403, "activities_refused"), (429, "rate_limit"),
    (500, "activities_not_a_list")])
def test_activities_that_are_refused_stop_the_list(served, page, status, guard):
    served.status["/zz/api/activities"] = status
    stops(page, guard)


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
    served.activities[0]["link"]["link"] = "%s/zz/%s?a=2" % (served.product, contract_id(1))
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    assert take(page, tmp_path, one) is True
    assert served.count(contract_id(1) + "?a=1") == 1 and served.count(contract_id(1) + "?a=2") == 1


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
    served.pages["/versicherung/zorvex.html"] = "<h1>Zorvex Quint</h1>"
    served.activities.append(activity(2, link=served.product + "/versicherung/zorvex.html",
                                      key="insurance", label="Zorvex"))
    app = run(tmp_path, monkeypatch, page, "--pilot")
    with pytest.raises(ListNotRead):
        app.cmd_pilot()
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1
    assert listing.last(app) == listing.STOPPED
    said = " ".join(capsys.readouterr().out.split())
    assert "1 activities were passed over" in said and "did not read the whole list" in said
    written, = (tmp_path / "out" / "Diagnostics").glob("failure-*.json")
    report = json.loads(written.read_text(encoding="utf-8"))
    assert report["step"] == "read every contract"
    # Every word of the app's own reaches the file as itself.
    extra = report["extra"]
    assert extra["skipped"] == {"another_page": 1}
    assert extra["each_skipped"] == [{
        "product": "insurance", "why": "another page", "json_answers": 0, "document_answers": 0,
        "path_fields": 2, "page_known": False}]
    assert extra["rows"]["taken"] == 1 and extra["downloads"] == {"whole_pdf": 1}
    text = written.read_text(encoding="utf-8")
    for word in ("Zorvex", "Quint", contract_id(1), "Rechnung", "127.0.0.1", "Strom"):
        assert word not in text, word


def test_every_word_of_the_facts_is_one_a_failure_file_keeps():
    """A word off PaperPull's list leaves a file as its shape, which would
    say nothing of which step failed."""
    import re
    from paperpull_core.words import shape_tree, words_for
    text = (APP / "check24_site.py").read_text(encoding="utf-8")
    words = set(re.findall(r'_count\("[a-z_]+", "([a-z0-9_]+)"', text))
    words |= set(re.findall(r'guard="([a-z0-9_]+)"', text)) | set(re.findall(r'return "([a-z]+_[a-z0-9_]+)"', text))
    words |= set(re.findall(r'_stop\([^)]*?"([a-z]+_[a-z_]+)"\)', text, re.S))
    words |= {w for w, _ in site._PRODUCTS} | set(site._SIGN_IN) | set(site._ROWS_LEFT)
    words |= {"each_skipped", "contracts_read_by_product", "not_whole", "addresses", "dates", "why",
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
    "https://a.check24.de/bestellen", "https://a.check24.de/zahlungsart/aendern"])
def test_an_address_of_an_action_is_known_by_its_words(url):
    assert site.names_an_action(url)
    assert site._refused_load(url) == "names_an_action"


def test_only_a_contracts_own_page_is_one():
    page = "https://mobil.check24.de/zz/123abc45defghi6jk7"
    assert site.contract_of(page + "?a=1") == "mobil.check24.de/zz/123abc45defghi6jk7"
    assert site.contract_of(page + "/") == site.contract_of(page)
    for url in (page + "/documents", "https://mobil.check24.de/zz/overview",
                "https://mobil.check24.com/zz/123abc45defghi6jk7", "http" + page[5:],
                "https://mobil.check24.de/123abc45defghi6jk7"):
        assert site.contract_of(url) == "", url
