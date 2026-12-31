"""Synthetic user filter events for the original ING fake pages.
No production function is patched, and no browser or network is used.
"""
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.parse import urlencode

from playwright.sync_api import TimeoutError

import ing_site as site

# Independent fixture for the observed form, not taken from production guard.
FIELDS = {"betreff": "", "erweiterterFilter:zeitraum:zeitraum": "MONATE120",
          "erweiterterFilter:kontenFilter": "0", "erweiterterFilter:dokumentArten": "0"}
FORM = dict(FIELDS, **{"erweiterterFilter:filtern": "1"})


class Request:
    def __init__(self, address, frame, method="POST"):
        self.url = address
        self.method = method
        self.frame = frame
        self.resource_type = "xhr" if method == "POST" else "document"
        self.post_data = urlencode(FORM) if method == "POST" else None
        self.redirected_from = None

    def is_navigation_request(self):
        return self.resource_type == "document"


class Response:
    def __init__(self, req):
        self.request, self.url = req, req.url
        self.status = 200
        self.from_service_worker = False
        self.headers = {"content-type": "text/xml" if req.method == "POST" else "text/html"}


class ListGetSession:
    def __init__(self, page):
        self.page = page
        self.events = {}
        self.decision = None

    def on(self, name, callback):
        assert name not in self.events
        self.events[name] = callback

    def send(self, command, args=None):
        if command == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": self.page.main_frame}}}
        if command in ("Fetch.continueRequest", "Fetch.failRequest"):
            self.decision = command
            return
        assert command in ("Network.enable", "Network.setCacheDisabled", "Network.setBypassServiceWorker", "Fetch.enable",
                           "Fetch.disable", "Network.disable", "Page.stopLoading")

    def detach(self):
        self.page.list_session = None

    def navigate(self, address):
        page = self.page
        request = {"method": "GET", "url": address}
        event = {"frameId": page.main_frame, "resourceType": "Document", "requestId": "req",
                 "networkId": "net", "request": dict(request, **page.refresh_request)}
        self.events["Fetch.requestPaused"](event)
        if self.decision != "Fetch.continueRequest":
            raise RuntimeError("fixture request refused")
        page.list_requests.append(event["request"])
        self.decision = None
        headers = [{"name": "Content-Type", "value": page.refresh_content_type}]
        if page.refresh_location:
            headers.append({"name": "Location", "value": page.refresh_location})
        self.events["Fetch.requestPaused"](dict(event, responseStatusCode=page.refresh_status,
                                               responseHeaders=headers))
        if self.decision != "Fetch.continueRequest":
            raise RuntimeError("fixture response refused")
        if page.refresh_frame:
            # The list embeds a frame, whose own page loads as a Document.
            self.decision = None
            self.events["Fetch.requestPaused"]({
                "frameId": "embedded", "resourceType": "Document", "requestId": "frame",
                "networkId": "frame-net", "request": {"method": "GET", "url": page.refresh_frame}})
            page.frame_decisions.append(self.decision)
        self.events["Network.responseReceived"]({
            "requestId": "net", "type": "Document",
            "response": {"url": address, "status": page.refresh_status}})
        page.version += 1
        if page.refresh_shortened:
            page.maximum_address = None
        response = Response(Request(address, page.main_frame, "GET"))
        response.headers["content-type"] = page.refresh_content_type
        return response


class Element:
    def __init__(self, page):
        self.page, self.epoch = page, page.table_epoch

    def evaluate(self, script):
        assert script == "el => !el.isConnected"
        return self.epoch != self.page.table_epoch


class SupervisedPage:
    main_frame = "main"

    def init_supervised(self):
        self.context = self
        self.listeners = {}
        self.table_epoch = 0
        self.maximum_address = None
        self.manual_filters = []
        self.apply_filter = True
        self.finish_filter = True
        self.manual_gets = []
        self.list_session = None
        self.list_requests = []
        self.refresh_status = 200
        self.refresh_location = ""
        self.refresh_content_type = "text/html"
        self.refresh_shortened = False
        self.refresh_request = {}
        self.refresh_frame = ""
        self.frame_decisions = []
        # What ING's period control has selected, and whether the page came so.
        self.opens_at = ("MONATE12", "1 Jahr")
        self.reset_period()

    def reset_period(self):
        """A page opened afresh, at the period ING opens it at."""
        self.period = self.opens_at + (True,)

    def apply_maximum(self):
        """The holder's filter: the rows are new and the page is the same."""
        self.period = ("MONATE120", "max. Zeitraum (10 Jahre)", False)

    def supervised_evaluate(self, js, arg=None):
        if js == "() => performance.timeOrigin":
            return self.version - self.table_epoch + 1
        if js == site._FILTER_STATE_JS:
            assert dict(arg) == FIELDS
            return self.maximum_address == self.url
        if js == site._PERIOD_JS:
            assert arg == "erweiterterFilter:zeitraum:zeitraum"
            return self.period and dict(zip(("value", "label", "loaded"), self.period))
        raise AssertionError("unexpected supervised evaluate")

    def on(self, name, callback):
        assert name in ("request", "requestfinished") and name not in self.listeners
        self.listeners[name] = callback

    def remove_listener(self, name, callback):
        assert self.listeners.pop(name) is callback

    @contextmanager
    def expect_response(self, matching, timeout):
        assert timeout in (10000, 15000, 120000)
        pending = SimpleNamespace(value=None)
        yield pending
        if not self.apply_filter:
            raise TimeoutError("fixture wait expired")
        area = site._list_area(self.url)
        assert area
        request = Request(self.url, self.main_frame)
        self.listeners["request"](request)
        response = Response(request)
        if not matching(response):
            request = Request(self.url, self.main_frame, "GET")
            self.listeners["request"](request)
            response = Response(request)
            assert matching(response)
            assert self.maximum_address == self.url
            self.manual_gets.append(self.url)
            self.version += 1
            pending.value = response
            self.listeners["requestfinished"](request)
            return
        self.table_epoch += 1
        self.version += 1
        self.manual_filters.append((area, getattr(self, "current", "")))
        if hasattr(self, "filtered"):
            self.filtered.discard(area)
        # ING can leave the account callback address in the address bar.
        # No navigation took place and performance.timeOrigin stays put.
        self.maximum_address = self.url
        self.apply_maximum()
        if self.finish_filter:
            self.listeners["requestfinished"](request)
        pending.value = response

    def wait_for_load_state(self, state, timeout):
        assert state == "domcontentloaded" and timeout == 30000

    def new_cdp_session(self, page):
        assert page is self and self.list_session is None
        self.list_session = ListGetSession(self)
        return self.list_session
