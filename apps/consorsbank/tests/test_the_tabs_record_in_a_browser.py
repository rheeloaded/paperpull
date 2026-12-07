"""The tab's record of the page's list calls, in a real browser.

The app reads the Online-Archiv's list call from the browser's own record
of the page's requests, and takes off the entries its own fetches added.
Once that record is full the browser adds nothing more, so a fetch of the
app's that left no entry must not take off one of the page's (#178). Each
run in the same tab still reads the whole list.

A simulated archive in Playwright's own Chromium, never the Edge or Chrome
on this computer, with every name resolved to nowhere and every request
answered by the test, so nothing reaches the bank. Every value is invented.
"""
import json
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import consorsbank_site as site

pw_api = pytest.importorskip("playwright.sync_api")

ARGS = ["--disable-extensions", "--disable-sync", "--no-first-run",
        "--disable-background-networking", "--disable-component-update",
        "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND"]

USER, OWNER, ACCOUNT = "481516234", "7300194825", "520734619"
ORIGIN = "https://www.consorsbank.de"
LIST = ORIGIN + "/web-document-service/api/users/%s/documents/account-documents/v1" % USER
ARCHIVE = ORIGIN + "/web/Mein-Konto-und-Depot/Online-Archiv?accountNo=" + ACCOUNT
FIRST = LIST + "?" + urlencode([("pageSize", "2"), ("pageNo", "0"),
                                ("backendOwnerNumber", OWNER), ("accounts", ACCOUNT),
                                ("dateFrom", "2024-01-01"), ("dateTo", "2026-11-30"),
                                ("docTypeId", "0")])
STAMP = "2026-11-02T09:14:00"
DOCS = [{"docId": "40219384%02d" % n, "docName": "Finanzreport",
         "docFileName": "Finanzreport_%02d.pdf" % n, "docDate": "2026-%02d-28" % (11 - n),
         "docReadTimestamp": STAMP, "docFirstReadTimestamp": STAMP} for n in range(1, 6)]

PAGE = """<h1>Online-Archiv</h1>
<script>const x = new XMLHttpRequest(); x.open('GET', %s); x.send();</script>
""" % json.dumps(FIRST)


def _answer(route):
    url = route.request.url
    if url.startswith(LIST + "?"):
        n = int(dict(parse_qsl(urlsplit(url).query))["pageNo"])
        docs = DOCS[n * 2:n * 2 + 2]
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"size": len(docs), "totalSize": len(DOCS),
                                       "documents": docs}))
        return
    route.fulfill(status=200, content_type="text/html", body=PAGE)


@pytest.fixture
def browser():
    with pw_api.sync_playwright() as driver:
        try:
            b = driver.chromium.launch(headless=True, args=ARGS)
        except Exception as e:
            pytest.skip("no browser to drive: %s" % e)
        try:
            yield b
        finally:
            b.close()


def _archive(browser, buffer=None):
    context = browser.new_context()
    context.route("**/*", _answer)
    if buffer is not None:
        context.add_init_script("performance.setResourceTimingBufferSize(%d)" % buffer)
    page = context.new_page()
    page.goto(ARCHIVE)
    page.wait_for_function(
        "() => performance.getEntriesByType('resource').some(e => e.name.includes('pageNo=0'))")
    return page


@pytest.fixture(autouse=True)
def fresh_listing():
    site._listing.clear()
    site._summary.clear()
    yield
    site._listing.clear()
    site._summary.clear()


@pytest.mark.parametrize("buffer", [None, 1, 2])
def test_every_run_in_the_same_tab_reads_the_whole_list(browser, buffer):
    page = _archive(browser, buffer)
    for _ in range(4):
        rows = site.collect_documents(page)
        assert sorted(r["item_id"] for r in rows) == sorted(d["docId"] for d in DOCS)
        site._listing.clear()
    (call,) = site.list_calls(page)
    assert call["page_no"] == 0


def test_the_apps_own_entries_are_taken_off_the_record(browser):
    page = _archive(browser)
    site.collect_documents(page)
    assert site._calls_in(page) == [FIRST]
