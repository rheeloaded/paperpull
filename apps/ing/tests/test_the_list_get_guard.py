"""The guard around the one GET that reads a confirmed Postbox list again.

The live run of #403 stopped before every second document. The Postbox
embeds a frame, a frame's page loads as a Document, and the guard took its
own blocking of that frame for a refusal of the list."""
from __future__ import annotations

import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
for p in (HERE, HERE.parents[1] / "core"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import ing_site as site  # noqa: E402

LIST = "https://banking.ing.de/app/postbox/postbox?x=synthetic"
GONE = "Protocol error (Fetch.failRequest): Invalid InterceptionId."
DISABLED = "Protocol error (Fetch.failRequest): Fetch domain is not enabled"


class Session:
    """Records what the guard answers. `error` is raised for each block."""

    def __init__(self):
        self.answers, self.error, self.late = [], "", None

    def on(self, name, callback):
        pass

    def send(self, command, args=None):
        if command == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": "main"}}}
        if command in ("Fetch.failRequest", "Fetch.continueRequest"):
            self.answers.append((command, args["requestId"]))
            if self.error:
                raise RuntimeError(self.error)
        if command == "Fetch.disable" and self.late:
            self.late()

    def detach(self):
        pass


class Page:
    def __init__(self):
        self.context, self.session = self, Session()

    def new_cdp_session(self, _page):
        return self.session


def paused(request_id="list", frame="main", kind="Document", url=LIST, **more):
    return dict({"requestId": request_id, "networkId": request_id + "-net", "frameId": frame,
                 "resourceType": kind, "request": {"method": "GET", "url": url}}, **more)


def answer_list(guard):
    guard._paused(paused())
    guard._paused(paused(responseStatusCode=200,
                         responseHeaders=[{"name": "Content-Type", "value": "text/html"}]))
    guard._response({"requestId": "list-net", "response": {"url": LIST, "status": 200}})


@pytest.mark.parametrize("url", ["https://elsewhere.example/frame", LIST])
def test_an_embedded_frame_is_blocked_and_the_list_stays_verified(url):
    page = Page()
    with site._ExactListGet(page, LIST) as guard:
        answer_list(guard)
        guard._paused(paused("frame", frame="embedded", url=url))
        assert page.session.answers[-1] == ("Fetch.failRequest", "frame")
        assert guard.verified()


@pytest.mark.parametrize("frame", ["main", "", None])
def test_another_page_in_the_list_tab_is_blocked_and_not_verified(frame):
    # Without a frame named it cannot be told from the tab's own page.
    page = Page()
    with site._ExactListGet(page, LIST) as guard:
        answer_list(guard)
        guard._paused(paused("other", frame=frame, url=LIST + "2"))
        assert page.session.answers[-1] == ("Fetch.failRequest", "other")
        assert not guard.verified()


def test_events_that_arrive_while_the_guard_closes_are_never_let_through():
    page = Page()
    guard = site._ExactListGet(page, LIST)

    def late():
        page.session.error = DISABLED
        guard._paused(paused("image", kind="Image"))
        guard._paused(paused("frame", frame="embedded"))
        # Even the list's own address, not asked for before.
        guard._paused(paused())

    page.session.late = late
    with guard:
        pass
    late()  # and after the session is gone
    assert page.session.answers == [("Fetch.failRequest", n) for n in ("image", "frame", "list")] * 2


@pytest.mark.parametrize("error, verified", [(GONE, True), (DISABLED, False)])
def test_a_block_that_fails_while_the_list_is_read(error, verified):
    # A request the page gave up is gone. A guard switched off guards nothing.
    page = Page()
    with site._ExactListGet(page, LIST) as guard:
        answer_list(guard)
        page.session.error = error
        guard._paused(paused("image", kind="Image"))
        page.session.error = ""
        assert guard.verified() is verified


def test_a_list_that_could_not_be_let_through_is_not_verified():
    page = Page()
    with site._ExactListGet(page, LIST) as guard:
        page.session.error = DISABLED
        answer_list(guard)
        page.session.error = ""
        assert not guard.verified()


def test_a_real_browser_reads_a_list_with_a_frame_in_it():
    pw_api = pytest.importorskip("playwright.sync_api")
    asked, release = [], threading.Event()

    class Bank(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b'<iframe src="/frame"></iframe><img src="/image">' + b" " * 4096)
            self.wfile.flush()
            # The rest of the list comes only once the frame has been asked for.
            release.wait(10)
            self.wfile.write(b"<p>the end</p>")

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Bank)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = "http://127.0.0.1:%d/list" % server.server_port
    try:
        with pw_api.sync_playwright() as driver:
            browser = driver.chromium.launch(headless=True)
            page = browser.new_page()
            with site._ExactListGet(page, address) as guard:
                def saw(event):
                    if event["request"]["url"].endswith("/frame"):
                        release.set()

                guard.session.on("Fetch.requestPaused", saw)
                response = page.goto(address, wait_until="domcontentloaded", timeout=30000)
                assert release.is_set()
                assert guard.verified()
                assert site._confirmed_list_response(page, response, address)
                assert asked == ["/list"]
            browser.close()
    finally:
        release.set()
        server.shutdown()
        server.server_close()
