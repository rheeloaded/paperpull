"""closing_tabs closes the tabs a run opened, never waiting on one for good.

In a real browser started as a program of its own and attached over CDP,
as at home. Whether a tab is gone is read from the browser's own list of
tabs (testkit.tabs_of), not from Playwright, so the code under test is not
its own judge. A close that never finishes is made by
testkit.ClosesThatNeverFinish, which keeps the tab really open.
"""
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "core"))

pytest.importorskip("playwright.sync_api", reason="needs a browser")

from paperpull_core import browser as browser_launcher  # noqa: E402
from paperpull_core import closing_tabs  # noqa: E402
from paperpull_core import testkit  # noqa: E402

HOSTS = "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1, EXCLUDE localhost"
SLACK_S = 8.0

LEAVE = b"""<!doctype html><title>Leave</title><p id="p">Unsaved</p><script>
addEventListener('beforeunload', e => {
  navigator.sendBeacon('/beacon/beforeunload'); e.preventDefault(); e.returnValue = 'x';
});
</script>"""


class Site:
    def __init__(self):
        self.heard = []
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                site.heard.append(self.path)
                body = LEAVE if self.path.startswith("/leave") else b"<!doctype html><title>Tab</title><p>A tab"
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                site.heard.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def url(self, path):
        return "http://localhost:%d%s" % (self.httpd.server_address[1], path)


@pytest.fixture(scope="module")
def site():
    s = Site()
    yield s
    s.httpd.shutdown()
    s.httpd.server_close()


@pytest.fixture(scope="module")
def attached(tmp_path_factory):
    found = browser_launcher.browser_candidates(mode=browser_launcher.BUNDLED)
    if not found:
        pytest.skip("no browser to drive")
    try:
        with testkit.drawn_browser(found[0][1], lambda: tmp_path_factory.mktemp("profile"),
                                   args=(HOSTS,)) as url:
            yield url
    except testkit.NoDebugPort:
        pytest.skip("the browser opened no debugging port")


@pytest.fixture(scope="module")
def context(attached):
    from playwright.sync_api import sync_playwright
    driver = sync_playwright().start()
    try:
        yield driver.chromium.connect_over_cdp(attached).contexts[0]
    finally:
        driver.stop()


@pytest.fixture()
def run_tab(context, site):
    """The run's own tab, open for the whole test, closed after it."""
    tab = context.new_page()
    tab.goto(site.url("/run"))
    yield tab
    for t in list(context.pages):
        if t is not tab and not t.is_closed() and "/run" not in (t.url or "") and "/ready" not in (t.url or ""):
            try:
                t.close()
            except Exception:
                pass
    try:
        tab.close()
    except Exception:
        pass


def opened(context, site, path="/tab"):
    tab = context.new_page()
    tab.goto(site.url(path))
    return tab


def listed(attached, tab_url) -> bool:
    return any(t.get("url") == tab_url for t in testkit.tabs_of(attached))


def test_a_tab_that_closes_normally_is_gone_and_costs_no_wait(context, site, attached, run_tab, caplog):
    tab = opened(context, site, "/tab?a1")
    caplog.set_level("INFO")
    started = time.monotonic()
    left = closing_tabs.close_tabs([tab])
    took = time.monotonic() - started
    assert left == []
    # Less than the wait, so a tab that went at once never paid it.
    assert took < closing_tabs.WAIT_S, "a tab that closed at once cost %.1f s" % took
    assert not listed(attached, site.url("/tab?a1"))
    assert "still open" not in caplog.text
    assert not run_tab.is_closed()


def test_several_tabs_one_stuck_closes_the_others(context, site, attached, run_tab, monkeypatch, caplog):
    tabs = [opened(context, site, "/tab?a2-%d" % i) for i in range(3)]
    stuck = testkit.ClosesThatNeverFinish(monkeypatch, release_after=60)
    stuck.stick(tabs[1])
    caplog.set_level("INFO")
    try:
        started = time.monotonic()
        left = closing_tabs.close_tabs(tabs)
        took = time.monotonic() - started
        assert left == [tabs[1]]
        assert took <= closing_tabs.WAIT_S + SLACK_S
        assert not listed(attached, site.url("/tab?a2-0"))
        assert not listed(attached, site.url("/tab?a2-2"))
        assert listed(attached, site.url("/tab?a2-1")), "the stuck tab closed, so it was not held"
        assert stuck.held >= 1
        assert caplog.text.count("still open") == 1
        assert "localhost" not in caplog.text and "a2-1" not in caplog.text
    finally:
        stuck.release()


def test_all_stuck_share_one_wait(context, site, run_tab, monkeypatch):
    tabs = [opened(context, site, "/tab?all-%d" % i) for i in range(3)]
    stuck = testkit.ClosesThatNeverFinish(monkeypatch, release_after=60)
    for t in tabs:
        stuck.stick(t)
    try:
        started = time.monotonic()
        left = closing_tabs.close_tabs(tabs)
        took = time.monotonic() - started
        assert len(left) == 3
        assert took <= closing_tabs.WAIT_S + SLACK_S, "three stuck tabs took %.1f s" % took
    finally:
        stuck.release()


def test_a_tab_already_closed_is_passed_over(context, site, run_tab, caplog):
    # A page may close only a tab its own script opened, as a site does.
    with context.expect_page() as made:
        run_tab.evaluate("window.w = window.open('/tab?a3')")
    tab = made.value
    run_tab.evaluate("window.w.close()")
    for _ in range(50):
        if tab.is_closed():
            break
        run_tab.wait_for_timeout(100)
    assert tab.is_closed()
    caplog.set_level("INFO")
    started = time.monotonic()
    assert closing_tabs.close_tabs([tab]) == []
    assert time.monotonic() - started < 1.0
    assert caplog.text == ""


def test_a_tab_that_cannot_be_asked_is_left_open_and_said_without_its_address(
        context, site, run_tab, monkeypatch, caplog):
    """A real tab whose session cannot be opened, as a context whose
    connection broke answers, with an address in the error's words."""
    tab = opened(context, site, "/tab?ask")

    def refuse(self, page):
        raise RuntimeError("could not attach to https://secure.example/acct/1234")

    monkeypatch.setattr(type(context), "new_cdp_session", refuse)
    caplog.set_level("INFO")
    assert closing_tabs.close_tabs([tab]) == [tab]
    assert not closing_tabs.close_tab(tab)
    assert "could not be asked to close (RuntimeError)" in caplog.text
    assert "secure.example" not in caplog.text and "1234" not in caplog.text
    monkeypatch.undo()
    tab.close()


def test_a_beforeunload_handler_is_not_run_as_playwright_does_not(context, site, attached, run_tab):
    def armed(path):
        tab = opened(context, site, path)
        tab.click("#p")
        dialogs = []
        tab.on("dialog", lambda d: (dialogs.append(d.type), d.dismiss()))
        return tab, dialogs

    control, control_dialogs = armed("/leave?control")
    control.close()
    # A beacon the handler sent would arrive after the close, so wait a beat.
    run_tab.wait_for_timeout(1000)
    heard_by_control = "/beacon/beforeunload" in site.heard
    site.heard.clear()

    tab, dialogs = armed("/leave?helper")
    assert closing_tabs.close_tabs([tab]) == []
    run_tab.wait_for_timeout(1000)
    assert not listed(attached, site.url("/leave?helper"))
    assert dialogs == control_dialogs == []
    assert ("/beacon/beforeunload" in site.heard) == heard_by_control


def test_a_contexts_only_tab_is_never_closed(context, site, caplog):
    """A context of its own with one tab, a real one, as the window the
    person was told to keep open is."""
    other = context.browser.new_context()
    try:
        only = other.new_page()
        only.goto(site.url("/tab?only"))
        caplog.set_level("INFO")
        assert closing_tabs.close_tabs([only]) == [only]
        assert not only.is_closed()
        assert "only open tab was left open" in caplog.text
    finally:
        other.close()
