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
    def __init__(self, address, frame):
        self.url = address
        self.method = "POST"
        self.frame = frame
        self.resource_type = "xhr"
        self.post_data = urlencode(FORM)
        self.redirected_from = None


class Response:
    def __init__(self, req):
        self.request, self.url = req, req.url
        self.status = 200
        self.headers = {"content-type": "text/xml"}


class Element:
    def __init__(self, page):
        self.page, self.epoch = page, page.table_epoch

    def evaluate(self, script):
        assert script == "el => !el.isConnected"
        return self.epoch != self.page.table_epoch


class SupervisedPage:
    main_frame = "main"

    def init_supervised(self):
        self.listeners = {}
        self.table_epoch = 0
        self.maximum_address = None
        self.manual_filters = []
        self.apply_filter = True
        self.finish_filter = True

    def supervised_evaluate(self, js, arg=None):
        if js == "() => performance.timeOrigin":
            return self.version - self.table_epoch + 1
        if js == site._FILTER_STATE_JS:
            assert dict(arg) == FIELDS
            return self.maximum_address == self.url
        raise AssertionError("unexpected supervised evaluate")

    def on(self, name, callback):
        assert name in ("request", "requestfinished") and name not in self.listeners
        self.listeners[name] = callback

    def remove_listener(self, name, callback):
        assert self.listeners.pop(name) is callback

    @contextmanager
    def expect_response(self, matching, timeout):
        assert timeout in (10000, 120000)
        pending = SimpleNamespace(value=None)
        yield pending
        if not self.apply_filter:
            raise TimeoutError("fixture wait expired")
        area = site._list_area(self.url)
        assert area
        request = Request(self.url, self.main_frame)
        self.listeners["request"](request)
        response = Response(request)
        assert matching(response)
        self.table_epoch += 1
        self.version += 1
        self.manual_filters.append((area, getattr(self, "current", "")))
        if hasattr(self, "filtered"):
            self.filtered.discard(area)
        # ING can leave the account callback address in the address bar.
        # No navigation took place and performance.timeOrigin stays put.
        self.maximum_address = self.url
        if self.finish_filter:
            self.listeners["requestfinished"](request)
        pending.value = response
