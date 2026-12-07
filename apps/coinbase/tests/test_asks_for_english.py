"""The run's own Coinbase tab asks Coinbase for English (#257).

Coinbase shows its pages in the language the browser asks for. A browser
that asks for German got the German statements page, which the app cannot
read. The tab the run works in now asks for English itself, over the
DevTools connection the run already holds, so nothing in the browser's
settings or at Coinbase changes, and no other tab is touched.

The browser test serves an invented page from this computer and reads the
language each request asked for. Nothing reaches Coinbase.
"""
import http.server
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import coinbase_site as site  # noqa: E402
import coinbase_docs as docs  # noqa: E402
from test_coinbase_site import built_app  # noqa: E402


class Tab:
    """A tab that remembers the headers it was told to send."""

    def __init__(self, url, lang="en"):
        self.url = url
        self.lang = lang
        self.headers = None
        self.loads = []

    def evaluate(self, script, *a):
        return self.lang

    def is_closed(self):
        return False

    def set_extra_http_headers(self, headers):
        self.headers = dict(headers)

    def goto(self, url, **kw):
        self.loads.append(url)
        self.url = url


class Context:
    def __init__(self, pages):
        self.pages = pages

    def new_page(self):
        tab = Tab("about:blank")
        self.pages.append(tab)
        return tab

    def set_default_timeout(self, ms):
        pass


class WorkTabAsksForEnglish(unittest.TestCase):

    def pick(self, ctx, cdp_mode):
        app, _ = built_app(self)
        app._context = ctx
        app._cdp_mode = cdp_mode
        app._requests = mock.MagicMock()
        with mock.patch.object(site, "set_download_dir"), \
                mock.patch.object(docs.capture, "clear_archived_copies"):
            return app.page()

    def test_the_attached_coinbase_tab_asks_for_english_and_no_other_tab_does(self):
        other = Tab("https://example.com/inbox")
        coinbase = Tab(site.STATEMENTS_URL)
        page = self.pick(Context([other, coinbase]), cdp_mode=True)
        self.assertIs(page, coinbase)
        self.assertEqual(coinbase.headers, {"Accept-Language": site.ASK_FOR_LANGUAGE})
        self.assertTrue(site.ASK_FOR_LANGUAGE.startswith("en-US"))
        self.assertIsNone(other.headers)

    def test_the_runs_own_browser_tab_asks_for_english(self):
        tab = Tab("about:blank")
        page = self.pick(Context([tab]), cdp_mode=False)
        self.assertIs(page, tab)
        self.assertEqual(tab.headers, {"Accept-Language": site.ASK_FOR_LANGUAGE})

    def test_a_tab_that_refuses_the_header_still_runs(self):
        tab = Tab(site.STATEMENTS_URL)

        def refuse(headers):
            raise RuntimeError("invented refusal")
        tab.set_extra_http_headers = refuse
        self.assertIs(self.pick(Context([tab]), cdp_mode=True), tab)
        self.assertFalse(site.ask_for_english(tab))


class StatementsInAnotherLanguageAreLoadedAgain(unittest.TestCase):
    """A tab already on the statements page was loaded before it asked for
    English, so a page there naming another language is loaded again."""

    def test_a_german_statements_page_is_loaded_again(self):
        tab = Tab(site.STATEMENTS_URL, lang="de")
        with mock.patch.object(site, "looks_signed_out", return_value=False), \
                mock.patch.object(site, "_wait_for_list", return_value=True):
            self.assertTrue(site.goto_documents(tab))
        self.assertEqual(tab.loads, [site.STATEMENTS_URL])

    def test_an_english_statements_page_is_kept(self):
        for lang in ("en", "en-US", ""):
            tab = Tab(site.STATEMENTS_URL, lang=lang)
            with mock.patch.object(site, "looks_signed_out", return_value=False), \
                    mock.patch.object(site, "_wait_for_list", return_value=True):
                self.assertTrue(site.goto_documents(tab))
            self.assertEqual(tab.loads, [], lang)


class _Heard(http.server.BaseHTTPRequestHandler):
    heard = []

    def do_GET(self):
        self.heard.append((self.path, self.headers.get("Accept-Language", "")))
        body = b"<!doctype html><html><body>invented</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture()
def server():
    _Heard.heard = []
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Heard)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % httpd.server_address[1], _Heard.heard
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture()
def german_browser():
    """A Chromium profile whose language list puts German first, as
    OberstK's did. The list is the profile's own setting, as in a real
    browser, not Playwright's locale emulation, which a person's browser
    never has. The full Chromium is used (channel "chromium"), since the
    headless shell sends no language from a profile at all. It also
    listens on a debugging port, as the browser a run attaches to does."""
    pw = pytest.importorskip("playwright.sync_api")
    td = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    (Path(td.name) / "Default").mkdir()
    (Path(td.name) / "Default" / "Preferences").write_text(
        json.dumps({"intl": {"accept_languages": "de-DE,de"}}), encoding="utf-8")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    driver = None
    try:
        driver = pw.sync_playwright().start()
        ctx = driver.chromium.launch_persistent_context(
            td.name, headless=True, channel="chromium",
            args=["--lang=de-DE", "--remote-debugging-port=%d" % port])
    except Exception as e:
        if driver is not None:
            driver.stop()
        td.cleanup()
        pytest.skip("no browser to drive: %s" % e)
    ctx.driver, ctx.cdp_url = driver, "http://127.0.0.1:%d" % port
    yield ctx
    ctx.close()
    driver.stop()
    td.cleanup()


def test_the_work_tab_asks_for_english_and_another_tab_still_asks_for_german(server, german_browser):
    url, heard = server
    work = german_browser.pages[0] if german_browser.pages else german_browser.new_page()
    other = german_browser.new_page()
    other.goto(url + "/before")
    assert heard[-1][1].lower().startswith("de"), heard
    assert site.ask_for_english(work) is True
    work.goto(url + "/work")
    other.goto(url + "/other")
    said = dict(heard)
    assert said["/work"] == site.ASK_FOR_LANGUAGE, heard
    assert said["/other"].lower().startswith("de"), heard


def test_the_ask_goes_when_the_run_detaches(server, german_browser):
    """The ask lasts only while the run is attached. Once the run lets go
    of the browser, which stays open as the person's own, the same tab asks
    for German again, so nothing of it is left in the tab or profile."""
    url, heard = server
    german_browser.pages[0].goto(url + "/start")
    run = german_browser.driver.chromium.connect_over_cdp(german_browser.cdp_url)
    tab = [p for p in run.contexts[0].pages if p.url.endswith("/start")][0]
    assert site.ask_for_english(tab) is True
    tab.goto(url + "/attached")
    run.close()
    again = german_browser.driver.chromium.connect_over_cdp(german_browser.cdp_url)
    try:
        tab = [p for p in again.contexts[0].pages if p.url.endswith("/attached")][0]
        tab.goto(url + "/detached")
    finally:
        again.close()
    said = dict(heard)
    assert said["/attached"] == site.ASK_FOR_LANGUAGE, heard
    assert said["/detached"].lower().startswith("de"), heard


class StopSaysOnlyWhatHappened(unittest.TestCase):
    """The stop on a page in another language says the window asked for
    English only when it did."""

    def said(self, asked):
        import contextlib
        import io
        app, _ = built_app(self)
        app._asked_english = asked
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            app.not_english(site.NotEnglish("invented"))
        return out.getvalue()

    def test_a_tab_that_took_the_ask_says_so(self):
        self.assertIn("asked Coinbase for English", self.said(True))

    def test_a_tab_that_refused_it_does_not_claim_it(self):
        said = self.said(False)
        self.assertNotIn("asked Coinbase for English", said)
        self.assertIn("browser's language list", said)
