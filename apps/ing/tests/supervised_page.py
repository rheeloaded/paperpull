"""Synthetic user filter and CDP events for the original ING fake pages.
No production function is patched, and no browser or network is used.
"""
from contextlib import contextmanager
from types import SimpleNamespace
from urllib.parse import urlencode

import ing_site as site

# Independent fixture for the observed form, not taken from production guard.
FIELDS = {"betreff": "", "erweiterterFilter:zeitraum:zeitraum": "MONATE120",
          "erweiterterFilter:kontenFilter": "0", "erweiterterFilter:dokumentArten": "0"}
FORM = dict(FIELDS, **{"erweiterterFilter:filtern": "1"})


class Request:
    def __init__(self, address, method, frame):
        self.url = address
        self.method = method
        self.frame = frame
        self.resource_type = "document" if method == "GET" else "xhr"
        self.post_data = None if method == "GET" else urlencode(FORM)
        self.redirected_from = None

    def is_navigation_request(self):
        return self.method == "GET"


class Response:
    def __init__(self, req):
        self.request, self.url = req, req.url
        self.status = 200
        self.from_service_worker = False
        self.headers = {"content-type": "text/xml" if req.method == "POST" else "text/html"}

    def finished(self):
        return None


class Element:
    def __init__(self, page):
        self.page, self.epoch = page, page.table_epoch

    def evaluate(self, script):
        assert script == "el => !el.isConnected"
        return self.epoch != self.page.table_epoch


class CDP:
    def __init__(self, page):
        self.page = page
        self.events = {}
        self.enabled = False
        self.cache_disabled = False
        self.decision = None

    def on(self, name, callback):
        assert name not in self.events
        self.events[name] = callback

    def send(self, command, args=None):
        if command == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": self.page.main_frame}}}
        if command == "Network.setCacheDisabled":
            self.cache_disabled = args["cacheDisabled"]
        elif command == "Fetch.enable":
            assert args["patterns"] == [
                {"urlPattern": "*", "resourceType": "Document", "requestStage": "Request"},
                {"urlPattern": "*", "resourceType": "Document", "requestStage": "Response"}]
            self.enabled = True
        elif command == "Fetch.disable":
            self.enabled = False
        elif command in ("Fetch.continueRequest", "Fetch.failRequest"):
            assert args["requestId"] == "request"
            assert self.decision is None
            self.decision = command
        elif command not in ("Network.enable", "Network.disable", "Page.stopLoading"):
            raise AssertionError("Unexpected CDP command " + command)

    def detach(self):
        assert not self.enabled and not self.cache_disabled
        self.page.cdp = None

    def navigate(self, address):
        assert self.enabled and self.cache_disabled
        event = {"frameId": self.page.main_frame, "resourceType": "Document",
                 "requestId": "request", "networkId": "network",
                 "request": {"method": "GET", "url": address}}
        for stage in (event, dict(event, responseStatusCode=200)):
            self.decision = None
            self.events["Fetch.requestPaused"](stage)
            if self.decision != "Fetch.continueRequest":
                raise RuntimeError("The synthetic CDP guard did not release this request")
        self.events["Network.responseReceived"]({"requestId": "network", "type": "Document",
                    "response": {"url": address, "status": 200}})


class SupervisedPage:
    main_frame = "main"

    def init_supervised(self):
        self.cdp = None
        self.context = self
        self.listeners = {}
        self.table_epoch = 0
        self.maximum_address = None
        self.approved_address = None
        self.manual_filters = []
        self.manual_gets = []
        self.guarded_gotos = []

    def supervised_evaluate(self, js, arg=None):
        if js == "() => performance.timeOrigin":
            return self.version + 1
        if js == site._FILTER_STATE_JS:
            assert dict(arg) == FIELDS
            return self.maximum_address == self.url
        raise AssertionError("unexpected supervised evaluate")

    def on(self, name, callback):
        assert name == "request" and name not in self.listeners
        self.listeners[name] = callback

    def remove_listener(self, name, callback):
        assert self.listeners.pop(name) is callback

    @contextmanager
    def expect_response(self, matching, timeout):
        assert timeout == 120000
        pending = SimpleNamespace(value=None)
        yield pending
        area = site._list_area(self.url)
        assert area
        # A simulated person performs exactly the requested action (the
        # request/response predicate differentiates filter from reload).
        for method in ("POST", "GET"):
            req = Request(self.url, method, self.main_frame)
            self.listeners["request"](req)
            res = Response(req)
            if not matching(res):
                continue
            if method == "POST":
                self.table_epoch += 1
                self.manual_filters.append((area, getattr(self, "current", "")))
                if hasattr(self, "filtered"):
                    self.filtered.discard(area)
                # Unique filtered address, without adopting a tab action URL.
                shown = "shown-" if "shown" in self.url else ""
                self.url = site._AREAS[area] + "?x=" + shown + "filtered-" + str(self.table_epoch)
                self.maximum_address = self.url
                self.approved_address = None
            else:
                assert self.maximum_address == self.url
                self.version += 1
                self.approved_address = self.url
                self.manual_gets.append(self.url)
            pending.value = res
            return
        raise AssertionError("The expected synthetic response was not accepted")

    def wait_for_load_state(self, state, timeout):
        assert state == "domcontentloaded" and timeout == 30000

    def new_cdp_session(self, page):
        assert page is self and self.cdp is None
        self.cdp = CDP(self)
        return self.cdp

    def guarded_goto(self, address):
        self.gotos.append(address)
        self.cdp.navigate(address)
        # Exact address must have been authorised by simulated user reload,
        # and a new view must not silently reuse the previous approval.
        assert address == self.approved_address == self.maximum_address == self.url
        self.guarded_gotos.append(address)
        self.version += 1
        if getattr(self, "signs_out_at", None) == site._AREAS[site._list_area(address)]:
            self.password = True
        return Response(Request(address, "GET", self.main_frame))
