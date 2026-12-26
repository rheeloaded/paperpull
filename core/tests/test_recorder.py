"""The recorder, and the four promises it makes to a tester.

A tester presses Record, clicks their way to a statement, and checks
the recording before attaching it. These are the things that must be true
of that file, tested against a fake page so no browser is needed.

    1. it will not start before the person is signed in
    2. no keystroke is captured, ever
    3. no cookie, header or stored token can reach the file
    4. a control is named by role, not by a class or a position
"""
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import paperpull_core.recorder as recorder
from paperpull_core.recorder import (REDACTED, Recorder, _CAPTURE_JS,
                                    concerns, page_to_watch,
                                    record_session)
from paperpull_core.redact import set_private_words

CORE = Path(__file__).resolve().parents[1] / "paperpull_core"


def safe(url):
    return (url or "").startswith("https://bank.example/")


class FakeLocator:
    def __init__(self, n=0):
        self._n = n

    def count(self):
        return self._n


class FakeFrame:
    parent_frame = None

    def __init__(self, url=""):
        self.url = url
        self.page = self

    def locator(self, sel):
        return type("L", (), {"count": lambda self: 0})()


class FakePage:
    """Enough of a Playwright page to drive the recorder."""

    def __init__(self, url="https://bank.example/accounts", passwords=0, hidden=0):
        """`passwords` are the password fields the page shows, `hidden`
        those it holds and never draws, as a sign-in window kept for later."""
        self.url = url
        self._passwords = passwords
        self._hidden = hidden
        self.handlers = {}
        self.bindings = {}
        self.evaluated = []
        self.init_scripts = []
        self.main_frame = FakeFrame(url)
        self.main_frame.page = self
        self.context = self
        self.removed = []
        self.opened_by = None

    def opener(self):
        return self.opened_by

    def locator(self, sel):
        if "password" not in sel:
            return FakeLocator(0)
        # Playwright's :visible keeps the fields the page draws.
        return FakeLocator(self._passwords + (0 if ":visible" in sel else self._hidden))

    def expose_binding(self, name, fn):
        self.bindings[name] = fn

    def add_init_script(self, script):
        # Playwright runs this on every document the page loads from now
        # on, which is the whole point of using it.
        self.init_scripts.append(script)

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, script, arg=None):
        self.evaluated.append((script, arg))
        return "installed"

    def on(self, event, handler):
        self.handlers.setdefault(event, []).append(handler)

    def remove_listener(self, event, handler):
        self.removed.append(event)
        if handler in self.handlers.get(event, []):
            self.handlers[event].remove(handler)

    # -- test helpers ----------------------------------------------------
    def fire(self, record):
        self.bindings["__ppRecorderPost"](None, record)

    def emit(self, event, *args):
        if event == "response":       # its request was sent first
            try:
                self.emit("request", args[0].request)
            except Exception:
                pass
        for h in list(self.handlers.get(event, [])):
            h(*args)


class FakeResponse:
    def __init__(self, url, ctype="application/json", status=200,
                 body=None, method="GET", post=None):
        self.url = url
        self.headers = {"content-type": ctype}
        self.status = status
        self._body = body
        self.request = type("R", (), {"method": method, "post_data": post, "resource_type": "xhr", "url": url,
                                       "post_data_buffer": post.encode() if isinstance(post, str) else post,
                                       "frame": FakeFrame("https://bank.example/accounts")})()

    def json(self):
        return self._body


def rec(page=None, **kw):
    page = page or FakePage()
    r = Recorder(page, is_safe_url=safe, provider="Bank", **kw)
    r.start()
    return r, page


@pytest.fixture(autouse=True)
def _clean():
    set_private_words([])
    yield
    set_private_words([])


# -- 1. it will not start before the person is signed in ----------------------

def test_a_password_field_on_the_page_refuses_the_recording():
    page = FakePage(passwords=1)
    r = Recorder(page, is_safe_url=safe)
    assert "password" in r.refusal()
    with pytest.raises(RuntimeError, match="password"):
        r.start()
    assert page.bindings == {}, "nothing may be installed on a sign-in page"


def test_a_password_field_the_page_never_draws_still_refuses_by_default():
    """The backstop counts every password field in the page. One kept out of
    sight may be the next step of a sign-in, so it refuses."""
    assert "password" in Recorder(FakePage(hidden=1), is_safe_url=safe).refusal()


def test_a_provider_that_keeps_a_window_undrawn_has_only_drawn_fields_counted():
    """Consorsbank keeps its sign-in window in every page, the bank's own
    included, and draws it only when asked. Counting that field refused
    every page a tester was signed in on (#178). Its site module asks for
    only the fields the page draws, and one drawn beside it still refuses."""
    drawn = recorder.DRAWN_PASSWORD_FIELD
    page = FakePage(hidden=1)
    r = Recorder(page, is_safe_url=safe, password_field=drawn)
    assert r.refusal() is None
    r.start()
    assert "__ppRecorderPost" in page.bindings
    shown = FakePage(passwords=1, hidden=1)
    assert "password" in Recorder(shown, is_safe_url=safe, password_field=drawn).refusal()


@pytest.mark.parametrize("value", ["", "input[type='text']", "input[type='password'] >> nth=9",
                                   None])
def test_no_site_module_can_switch_the_backstop_off(value):
    """Only the drawn fields are a choice. Anything else counts every one."""
    r = Recorder(FakePage(hidden=1), is_safe_url=safe, password_field=value)
    assert "password" in r.refusal()


def test_a_session_counts_the_password_fields_its_site_module_names(tmp_path, monkeypatch):
    import types
    from paperpull_core import recorder as mod
    monkeypatch.setattr(mod, "_wait_for_stop", lambda page, stop, say: None)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    said = []
    strict = types.SimpleNamespace(is_safe_url=safe, looks_signed_out=lambda p: False)
    assert mod.record_session(FakePage(hidden=1), strict, tmp_path / "a", provider="Bank",
                              owner="", say=said.append) is None
    assert any("Not recording" in s for s in said)
    said.clear()
    drawn = types.SimpleNamespace(is_safe_url=safe, looks_signed_out=lambda p: False,
                                  PASSWORD_FIELD=mod.DRAWN_PASSWORD_FIELD)
    mod.record_session(FakePage(hidden=1), drawn, tmp_path / "b", provider="Bank",
                       owner="", say=said.append)
    assert not any("Not recording" in s for s in said), said


def test_a_page_off_the_providers_site_refuses_the_recording():
    r = Recorder(FakePage(url="https://google.com/search"), is_safe_url=safe)
    assert "provider's own site" in r.refusal()
    with pytest.raises(RuntimeError):
        r.start()


def test_an_app_that_says_signed_out_refuses_the_recording():
    r = Recorder(FakePage(), is_safe_url=safe, looks_signed_out=lambda p: True)
    assert "not signed in yet" in r.refusal()
    with pytest.raises(RuntimeError):
        r.start()


def test_a_page_that_cannot_be_checked_refuses_the_recording():
    """The password check is the backstop. A backstop that cannot run is
    not one, so a page that will not answer the question is refused rather
    than assumed innocent."""
    class Unreadable(FakePage):
        def locator(self, sel):
            raise RuntimeError("target closed")

    r = Recorder(Unreadable(), is_safe_url=safe)
    assert "could not be checked" in r.refusal()
    with pytest.raises(RuntimeError, match="could not be checked"):
        r.start()
    assert r.page.bindings == {}, "nothing may be installed on a page we cannot read"


def test_a_provider_whose_own_check_is_unwell_does_not_lose_the_feature():
    """looks_signed_out belongs to the app and may be broken. That alone
    does not refuse, because the password check below it still runs."""
    def broken(_page):
        raise RuntimeError("this app's check is wrong")

    r = Recorder(FakePage(), is_safe_url=safe, looks_signed_out=broken)
    assert r.refusal() is None
    r.start()
    assert "__ppRecorderPost" in r.page.bindings


def test_a_signed_in_provider_page_is_allowed():
    r = Recorder(FakePage(), is_safe_url=safe, looks_signed_out=lambda p: False)
    assert r.refusal() is None
    r.start()
    assert "__ppRecorderPost" in r.page.bindings


# -- 2. no keystroke is captured, ever ----------------------------------------

def test_the_capture_script_listens_for_nothing_that_could_see_a_keystroke():
    """Not filtered afterwards. There is no listener to filter."""
    listened = set(re.findall(r'addEventListener\("(\w+)"', _CAPTURE_JS))
    # focusin and resize say when to look for a sign-in field, and no key
    # (#350).
    assert listened == {"click", "change", "submit", "focusin", "resize"}, listened
    for never in ("keydown", "keyup", "keypress", "input", "beforeinput", "paste"):
        assert never not in listened


def test_the_capture_script_never_reads_an_input_value():
    """The value attribute can hold the contents of a prefilled field. It is
    read once, as the caption of a button that is an input (#399, round 10)."""
    assert ".value" not in _CAPTURE_JS.replace("el.options[el.selectedIndex]", "")
    assert _CAPTURE_JS.count('getAttribute("value")') == 1
    at = _CAPTURE_JS.index('getAttribute("value")')
    assert 'tag === "input" && (kind === "submit" || kind === "button" || kind === "reset")' in \
        _CAPTURE_JS[at - 200:at]


def test_a_field_is_never_named_by_what_is_already_in_it():
    """`.value` is not the only way to read what is in a field.

    A server-rendered textarea holds its contents as a text node, so
    innerText reads them, and a form with the account holder's address
    pre-filled would have named the field after the address. Checked
    against the real script in a JS runtime before this was written, which
    is why the assertion is on the guard rather than on a behavior the
    FakePage cannot produce."""
    body = _CAPTURE_JS[_CAPTURE_JS.index("const nameOf"):
                       _CAPTURE_JS.index("const locate")]
    assert 'typed ? "" : ownText(el)' in body
    assert 'el.innerText' not in body and 'el.textContent' not in body
    assert 'tag === "textarea"' in body
    assert 'tag === "select"' in body


def test_a_typed_field_records_that_it_was_typed_into_and_not_what():
    r, page = rec()
    page.fire({"action": "fill", "locator": {"how": "id", "value": "searchBox"},
               "label": "Search", "value": "hunter2", "at": 1})
    step = r.steps[0]
    assert step["value"] == REDACTED
    assert "hunter2" not in json.dumps(r.report())


def test_a_dropdown_keeps_its_option_words_and_the_shape_of_its_numbers():
    """A statement picker's options are months and years, which is the
    signal. The month is a word on the list. The year leaves as its shape,
    which still says it is a year and where it sits."""
    r, page = rec()
    page.fire({"action": "select", "locator": {"how": "role", "role": "combobox",
                                               "name": "Statement period"},
               "label": "Statement period", "option": "March 2026", "at": 1})
    assert r.steps[0]["option"] == "March 9999"


def test_an_option_carrying_something_private_is_still_redacted():
    set_private_words(["Dana"])
    r, page = rec()
    page.fire({"action": "select", "locator": {"how": "id", "value": "acct"},
               "label": "Account", "option": "Dana's checking 998877665",
               "at": 1})
    out = r.steps[0]["option"]
    assert "Dana" not in out and "998877665" not in out


# -- 3. no session can reach the file ------------------------------------------

def _code_only(path: Path) -> str:
    """The file with its comments and strings taken out, so a docstring
    that promises never to read a cookie does not read as reading one."""
    import io
    import tokenize
    kept = []
    with io.open(path, encoding="utf-8") as fh:
        for tok in tokenize.generate_tokens(fh.readline):
            if tok.type not in (tokenize.COMMENT, tokenize.STRING):
                kept.append(tok.string)
    return " ".join(kept)


def test_the_recorder_never_asks_for_a_cookie_a_header_or_storage():
    """Requirement 3 holds because the code to violate it is not there."""
    src = _code_only(CORE / "recorder.py")
    for never in ("cookies", "storage_state", "add_cookies", "all_headers",
                  "localStorage", "sessionStorage"):
        assert never not in src, never


def test_a_request_is_described_by_names_and_shapes_not_values():
    r, page = rec()
    page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                              "name": "Statements"}, "label": "Statements", "at": 1})
    page.emit("response", FakeResponse(
        "https://bank.example/api/docs?acct=99887766&type=STATEMENT",
        body={"documents": [{"id": "abc", "balance": 1234.56}], "count": 1},
        method="POST", post='{"accountId": "X1", "year": 2026}'))
    entry = r.requests[0]
    assert entry["query"] == "acct=99999999&type=STATEMENT"
    assert entry["post_keys"] == ["accountId", "year"]
    assert entry["shape"] == {"documents": ["list of 1", {"id": "str", "balance": "float"}],
                              "count": "int"}
    blob = json.dumps(r.report())
    for value in ("1234.56", "X1", "99887766"):
        assert value not in blob, value


def test_a_password_help_preference_with_a_user_id_leaves_later_steps_readable():
    r, page = rec()
    page.emit("response", FakeResponse(
        "https://bank.example/api/preferences", method="POST",
        post='{"userId":"x","showPasswordHelp":false}', body={"saved": True}))
    page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                              "name": "Statements"}, "label": "Statements"})
    page.emit("response", FakeResponse("https://bank.example/api/docs", body={"count": 1}))

    report = r.stop()
    preference, documents = report["requests"]
    assert preference["shape"] == recorder.NOT_READ
    assert "sign_in_seen" not in report["dropped"]
    assert report["steps"][0]["label"] == "Statements"
    assert documents["shape"] == {"count": "int"}


@pytest.mark.parametrize("body", [
    {"password": "sample"}, {"accountPIN": "sample"}, {"pass_code": "sample"},
    {"userId": "u", "password1": "sample"},
    {"username": "u", "otp": "sample"}, {"clientSecret": "sample"}, {"memorableword": "sample"},
    {"securityAnswer": "sample"}, {"operationName": "LoginMutation", "query": "mutation LoginMutation"},
    {"operationName": "Authenticate", "variables": {}},
    *[{key: "sample"} for key in ("pw", "pwd", "passwort", "kennwort", "passphrase", "credential")],
    [{"operationName": "DocumentList", "extensions": {}}] * 10 + [
        {"operationName": "AccountSignIn", "extensions": {}}],
    {"variables": [{"input": {"security_answer": "sample"}}]},
])
def test_a_sign_in_body_at_an_ordinary_address_is_not_described(body):
    r, page = rec()
    response = FakeResponse("https://bank.example/api/submit?ref=sample",
                            method="POST", post=json.dumps(body))
    reads = []
    response.json = lambda: reads.append(True)
    page.emit("response", response)
    (entry,) = r.requests
    assert entry["shape"] == recorder.NOT_READ
    assert not {"post_keys", "post_items", "operation", "batch", "query"} & set(entry)
    assert r.dropped["sign_in_request"] == 1 and reads == []

    follow_up = FakeResponse("https://bank.example/api/continue?reference=January")
    follow_up.json = lambda: reads.append(True)
    page.emit("response", follow_up)
    entry = r.requests[-1]
    assert "query" not in entry
    assert entry["shape"] == recorder.NOT_READ
    assert r.dropped["sign_in_request"] == 2 and reads == []


@pytest.mark.parametrize("action", ["click", "select", "check"])
def test_a_click_or_choice_after_a_sign_in_keeps_no_name_or_choice(action):
    r, page = rec()
    page.fire({"action": "sign_in"})
    page.fire({"action": action, "locator": {"how": "role", "role": "button", "name": "7"},
               "label": "7", "option": "q", "checked": True})
    (step,) = r.report()["steps"]
    assert step["action"] == action
    assert step["label"] == "" and step["locator"] == {"how": "unresolved"}
    assert not step.get("option") and "checked" not in step


@pytest.mark.parametrize("key", ["answer", "pin", "otp", "secret"])
def test_an_ambiguous_key_needs_a_sign_in_context(key):
    r, page = rec()
    page.emit("response", FakeResponse("https://bank.example/api/data",
                                      method="POST", post=json.dumps({key: "sample"}),
                                      body={"count": 1}))
    assert r.requests[-1]["shape"] == {"count": "int"}
    assert not r._sign_in_seen

    page.emit("response", FakeResponse("https://bank.example/api/data", method="POST",
                                      post=json.dumps({"userName": "u", "input": {key: "sample"}})))
    assert r.requests[-1]["shape"] == recorder.NOT_READ and r._sign_in_seen


@pytest.mark.parametrize("media_type, ordinary, signing_in", [
    ("application/x-www-form-urlencoded; charset=UTF-8",
     b"answer=Zorvexquill&year=pwd%3DZorvexquill", b"user=u&%70%77%64=Zorvexquill"),
    ('multipart/form-data; boundary="form-boundary"',
     b'--form-boundary\r\nContent-Disposition: form-data; name="year"; filename="pwd"\r\n'
     b'\r\npwd=Zorvexquill\r\n--form-boundary--\r\n',
     b'--form-boundary\r\nContent-Disposition: form-data; name="attachment"; filename="x"\r\n'
     b'Content-Type: application/octet-stream\r\n\r\n\xff\r\n'
     b'--form-boundary\r\nContent-Disposition: form-data; name="passwort"\r\n'
     b'\r\nZorvexquill\r\n--form-boundary--\r\n'),
], ids=["urlencoded", "multipart"])
def test_a_form_body_is_checked_by_its_field_names(media_type, ordinary, signing_in):
    r, page = rec()
    reads = []
    for body in (ordinary, signing_in):
        response = FakeResponse("https://bank.example/api/data", method="POST",
                                post=body.decode("utf-8", errors="replace"))
        response.request.headers = {"content-type": media_type}
        response.request.post_data_buffer = body
        response.json = lambda: (reads.append(True), {"count": 1})[1]
        page.emit("response", response)
    first, second = r.requests
    assert first["shape"] == {"count": "int"} and reads == [True]
    assert second["shape"] == recorder.NOT_READ and r._sign_in_seen
    assert not {"post_keys", "post_items", "operation"} & set(second)
    assert "zorvexquill" not in json.dumps(r.report()).lower()


def test_html_responses_are_not_recorded_by_default():
    r, page = rec()
    response = FakeResponse("https://bank.example/postbox", ctype="text/html")
    response.request.resource_type = "document"
    page.emit("response", response)
    assert r.requests == []


def test_opted_in_html_records_metadata_but_does_not_read_request_or_response_bodies():
    r, page = rec(include_html=True)
    accessed = []

    class Request:
        method = "POST"
        resource_type = "document"

        @property
        def post_data(self):
            accessed.append("post_data")
            return "owner=QxSecret"

    response = FakeResponse("https://bank.example/postbox?account=QxToken123456&filter=income",
                            ctype="text/html")
    response.request = Request()

    def body():
        accessed.append("response body")
        return {"owner": "QxSecret"}

    response.json = body
    page.emit("response", response)
    assert len(r.requests) == 1
    assert r.requests[0]["type"] == "html" and r.requests[0]["method"] == "POST"
    assert r.requests[0]["query_keys"] == ["account", "filter"]
    assert accessed == []
    assert "QxSecret" not in json.dumps(r.report())
    assert "QxToken123456" not in json.dumps(r.report())
    assert "income" not in json.dumps(r.report())


def test_opted_in_html_only_records_document_or_fetch_responses_on_the_provider():
    r, page = rec(include_html=True)
    for resource_type in ("document", "xhr", "fetch", "image"):
        response = FakeResponse("https://bank.example/postbox", ctype="text/html")
        response.request.resource_type = resource_type
        page.emit("response", response)
    external = FakeResponse("https://other.example/postbox", ctype="text/html")
    external.request.resource_type = "document"
    page.emit("response", external)
    assert [entry["type"] for entry in r.requests] == ["html", "html", "html"]
    assert r.dropped["off_host_request"] == 1


def test_opted_in_html_omits_query_values_from_navigation_effects():
    r, page = rec(include_html=True)
    page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                              "name": "Documents"},
               "label": "Documents", "at": 1})
    page.main_frame.url = "https://bank.example/postbox?filter=income"
    page.emit("framenavigated", page.main_frame)
    assert r.steps[0]["effect"]["navigated"] is True
    assert "?" not in r.steps[0]["effect"]["landed_on"]
    assert "income" not in json.dumps(r.report())


def test_opted_in_html_reports_when_eligible_responses_exceed_the_limit(monkeypatch):
    monkeypatch.setattr(recorder, "_MAX_REQUESTS", 1)
    r, page = rec(include_html=True)
    html = FakeResponse("https://bank.example/postbox", ctype="text/html")
    html.request.resource_type = "document"
    ignored = FakeResponse("https://bank.example/image", ctype="image/png")
    page.emit("response", html)
    page.emit("response", ignored)
    page.emit("response", html)
    assert len(r.requests) == 1
    assert r.report()["dropped"]["request_limit"] == 1
    assert "The request limit was reached" in r.summary()


@pytest.mark.parametrize("attribute", ["resource_type", "method"])
def test_a_response_recording_failure_is_reported_without_exposing_its_error(attribute):
    r, page = rec(include_html=True)

    class BrokenRequest:
        @property
        def resource_type(self):
            if attribute == "resource_type":
                raise RuntimeError("private response details")
            return "document"

        @property
        def method(self):
            if attribute == "method":
                raise RuntimeError("private response details")
            return "GET"

    response = FakeResponse("https://bank.example/postbox", ctype="text/html")
    response.request = BrokenRequest()
    page.emit("response", response)
    report = r.report()
    assert report["dropped"]["unreadable_response"] == 1
    assert "1 answer(s) could not be recorded" in r.summary()
    assert "private response details" not in json.dumps(report)


def test_a_request_to_anywhere_but_the_provider_is_counted_not_described():
    r, page = rec()
    page.emit("response", FakeResponse("https://ads.example/track?uid=abc",
                                       body={"seen": True}))
    assert r.requests == []
    assert r.dropped["off_host_request"] == 1


# -- 4. a control is named by role, not by a class or a position ---------------

def test_the_capture_script_never_builds_a_class_or_position_locator():
    for never in ("className", "classList", "nth-child", "nthChild",
                  "getAttribute(\"class\")", "querySelectorAll"):
        assert never not in _CAPTURE_JS, never


def test_a_hashed_id_is_not_treated_as_stable():
    """Angular and styled-components ids change on every deploy."""
    hashy = re.search(r"const HASHY = (/.*?/i);", _CAPTURE_JS).group(1)
    assert "ng-" in hashy and "css-" in hashy and "[0-9]{6,}" in hashy


def test_role_and_name_come_first_in_the_preference_order():
    locate = _CAPTURE_JS.split("const locate = ", 1)[1].split("const up = ", 1)[0]
    order = re.findall(r'how: "(\w+)"', locate)
    assert order[0] == "role"
    assert order.index("testid") < order.index("text")
    assert order[-1] == "unresolved"


# -- the noise filter ----------------------------------------------------------

def test_a_click_on_nothing_nameable_is_dropped_as_wandering():
    r, page = rec()
    page.fire({"action": "click", "locator": {"how": "unresolved", "tag": "div"},
               "label": "  ", "at": 1})
    assert r.steps == []
    assert r.dropped["unresolved"] == 1


def test_the_same_click_twice_in_a_moment_is_one_click():
    r, page = rec()
    loc = {"how": "role", "role": "button", "name": "Download"}
    page.fire({"action": "click", "locator": loc, "label": "Download", "at": 1000})
    page.fire({"action": "click", "locator": loc, "label": "Download", "at": 1200})
    assert len(r.steps) == 1 and r.dropped["repeat"] == 1


def test_the_same_click_later_is_a_real_second_click():
    r, page = rec()
    loc = {"how": "role", "role": "button", "name": "Next"}
    page.fire({"action": "click", "locator": loc, "label": "Next", "at": 1000})
    page.fire({"action": "click", "locator": loc, "label": "Next", "at": 9000})
    assert len(r.steps) == 2


# -- what a step caused --------------------------------------------------------

def test_a_step_carries_what_it_set_off():
    r, page = rec()
    page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                              "name": "March 2026"}, "label": "March 2026", "at": 1})
    page.main_frame.url = "https://bank.example/statements/view"
    page.emit("framenavigated", page.main_frame)
    page.emit("response", FakeResponse("https://bank.example/api/pdf",
                                       ctype="application/pdf"))
    page.emit("download", type("D", (), {"suggested_filename": "stmt_998877665.pdf"})())
    effect = r.steps[0]["effect"]
    assert effect["navigated"] and effect["download"] and effect["requests"] == 1
    assert "998877665" not in effect["download_name"]


def test_the_capture_script_is_put_back_after_a_navigation():
    r, page = rec()
    before = len(page.evaluated)
    page.emit("framenavigated", page.main_frame)
    assert len(page.evaluated) > before, "a new document has no listeners"


def test_a_new_tab_is_noted_with_whether_it_left_the_provider():
    r, page = rec()
    page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                              "name": "View"}, "label": "View", "at": 1})
    tab = FakePage(url="https://docs.vendor.example/x")
    tab.opened_by = page
    page.emit("page", tab)
    assert r.steps[0]["effect"]["new_tab"] is True
    assert r.steps[0]["effect"]["new_tab_off_host"] is True


def test_an_unrelated_tab_gets_no_capture_script():
    r, page = rec()
    page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                              "name": "View"}, "label": "View", "at": 1})
    for opener in (None, FakePage()):
        tab = FakePage(url="https://elsewhere.test/")
        tab.opened_by = opener
        page.emit("page", tab)
        assert not (tab.init_scripts or tab.evaluated or tab.bindings or tab.handlers)
    assert r.steps[0]["effect"]["new_tab"] is False


def test_the_first_address_decides_whether_an_unrelated_tab_is_recorded():
    r, page = rec()

    def navigate(tab, url):
        tab.url = tab.main_frame.url = url
        tab.emit("framenavigated", tab.main_frame)

    provider = FakePage(url="about:blank")
    elsewhere = FakePage(url="chrome://newtab/")
    for tab in (provider, elsewhere):
        page.emit("page", tab)
        assert not (tab.init_scripts or tab.evaluated or tab.bindings)

    navigate(elsewhere, "https://elsewhere.test/")
    navigate(elsewhere, "https://bank.example/documents")
    assert not (elsewhere.init_scripts or elsewhere.evaluated or elsewhere.bindings)

    navigate(provider, "https://bank.example/documents")
    provider.fire({"action": "click", "label": "Download", "at": 1})
    direct = FakePage(url="https://bank.example/documents")
    direct.opened_by = FakePage()
    page.emit("page", direct)
    direct.fire({"action": "click", "label": "Statements", "at": 1000})
    assert [step["label"] for step in r.stop()["steps"]] == ["Download", "Statements"]


def test_a_fresh_tab_can_download_from_the_provider_before_a_page_commits():
    r, page = rec()
    page.fire({"action": "click", "label": "Statements", "at": 1})
    tab = FakePage(url="about:blank")

    def opener():
        tab.emit("download", SimpleNamespace(url="https://bank.example/files/statement.pdf",
                                             suggested_filename="statement.pdf"))
        return None

    tab.opener = opener
    page.emit("page", tab)
    tab.emit("download", SimpleNamespace(url="https://elsewhere.test/files/other.pdf",
                                         suggested_filename="other.pdf"))
    effect = r.stop()["steps"][0]["effect"]
    assert effect["download"] is True
    assert effect["download_from"] == "https://bank.example/files/statement.pdf"
    assert effect["download_off_host"] is False
    assert not (tab.init_scripts or tab.evaluated or tab.bindings)
    assert "download" in tab.removed


@pytest.mark.parametrize("starts_blank", [False, True], ids=["committed", "blank"])
def test_a_statement_viewer_seen_in_a_provider_popup_can_be_opened_directly(starts_blank):
    r, page = rec()
    viewer = "https://docs.vendor.example/statements"
    popup = FakePage(url="about:blank" if starts_blank else viewer)
    popup.opened_by = page
    page.emit("page", popup)
    if starts_blank:
        popup.url = popup.main_frame.url = viewer
        popup.emit("framenavigated", popup.main_frame)

    tab = FakePage(url="about:blank")
    page.emit("page", tab)
    tab.url = tab.main_frame.url = viewer
    tab.emit("framenavigated", tab.main_frame)
    assert "__ppRecorderPost" in tab.bindings
    tab.bindings["__ppRecorderPost"](
        {"page": tab}, {"action": "click", "label": "Statements", "at": 1})

    other = FakePage(url="https://docs.vendor.example/other")
    page.emit("page", other)
    assert not (other.bindings or other.handlers)

    (step,) = r.stop()["steps"]
    assert step["label"] == "Statements"
    assert step["on_the_providers_own_site"] is False


def test_a_tab_the_provider_opened_says_where_it_landed_as_a_shape():
    """A document is often shown in a tab of its own, and a recording that
    said only that a tab opened left out where (#170)."""
    r, page = rec()
    page.fire({"action": "click", "locator": {"how": "role", "role": "listitem"},
               "label": "", "at": 1})
    tab = FakePage(url="about:blank")
    tab.opened_by = page
    page.emit("page", tab)
    tab.main_frame.url = "https://bank.example/documents/48213977?token=Zorvexquill"
    tab.emit("framenavigated", tab.main_frame)
    landed = r.steps[0]["effect"]["opened_tab_landed_on"]
    assert landed.startswith("https://bank.example/documents/99999999")
    assert "48213977" not in landed and "Zorvexquill" not in landed
    assert "landed_on" not in r.steps[0]["effect"], "the first tab did not move"


def test_an_app_may_ask_for_deeper_answer_keys_and_never_a_value():
    deep = {"data": {"documentMailbox": {"documents": [{"id": "Zorvexquill",
                                                      "date": "2031-03-04"}]}}}
    default = Recorder(FakePage(), is_safe_url=safe)._json_shape(deep)
    assert default["data"]["documentMailbox"]["documents"][1] == "..."
    asked = Recorder(FakePage(), is_safe_url=safe, json_depth=7)._json_shape(deep)
    assert asked["data"]["documentMailbox"]["documents"][1] == {"id": "str", "date": "str"}
    assert "Zorvexquill" not in json.dumps(asked) and "2031" not in json.dumps(asked)
    capped = Recorder(FakePage(), is_safe_url=safe, json_depth=99)
    assert capped._json_depth == 8


# -- stopping ------------------------------------------------------------------

def test_stopping_takes_every_listener_back_off():
    r, page = rec()
    r.stop()
    for event in ("framenavigated", "response", "download"):
        assert event in page.removed, event


def test_stopping_silences_what_is_left_in_the_page():
    r, page = rec()
    r.stop()
    assert any("__ppRecorderPost = () => {}" in str(s) for s, _ in page.evaluated)


def test_a_recording_with_nothing_in_it_is_still_a_valid_report():
    r, _ = rec()
    report = r.stop()
    assert report["steps"] == [] and report["kind"] == "paperpull-recording"
    assert json.dumps(report)


def test_the_report_says_what_it_does_not_contain():
    r, _ = rec()
    assert "Typed values are never captured" in r.stop()["note"]


def test_the_summary_reads_as_a_sentence():
    r, page = rec()
    page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                              "name": "Bills"}, "label": "Bills", "at": 1})
    assert r.summary() == "1 step(s) (1 click), 0 provider request(s)"


# -- the guard's opinion, carried through ---------------------------------------

def test_the_apps_own_guard_verdict_rides_along_when_it_is_given():
    r, page = rec(is_safe_control=lambda t: "pay" not in t.lower())
    page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                              "name": "Pay bill"}, "label": "Pay bill", "at": 1})
    page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                              "name": "View statement"}, "label": "View statement", "at": 2})
    assert r.steps[0]["guard_allows"] is False
    assert r.steps[1]["guard_allows"] is True


def test_a_click_on_a_heading_or_a_paragraph_is_wandering():
    """The mouse landing on the page, not on a control. The live run put
    "Welcome back, [name]" in as a step until this."""
    r, page = rec()
    for tag in ("h1", "p", "span", "div"):
        page.fire({"action": "click", "locator": {"how": "text", "value": "Some words"},
                   "label": "Some words", "tag": tag, "at": 1})
    assert r.steps == []
    assert r.dropped["unresolved"] == 4


def test_a_div_that_carries_a_role_is_a_control_and_is_kept():
    r, page = rec()
    page.fire({"action": "click", "locator": {"how": "role", "role": "button",
                                              "name": "Download"},
               "label": "Download", "tag": "div", "at": 1})
    assert len(r.steps) == 1


def test_the_click_before_a_dropdown_changes_is_the_same_act():
    """A select fires click then change. Two steps for one thing sends the
    maintainer looking for a click that does not exist."""
    r, page = rec()
    loc = {"how": "role", "role": "combobox", "name": "Period"}
    page.fire({"action": "click", "locator": loc, "label": "Period", "at": 1000})
    page.fire({"action": "select", "locator": loc, "label": "Period",
               "option": "March 2026", "at": 1100})
    assert [s["action"] for s in r.steps] == ["select"]
    assert r.steps[0]["i"] == 0, "the step that remains is renumbered"


def test_a_click_long_before_a_change_is_its_own_step():
    r, page = rec()
    loc = {"how": "role", "role": "checkbox", "name": "PDF only"}
    page.fire({"action": "click", "locator": loc, "label": "PDF only", "at": 1000})
    page.fire({"action": "check", "locator": loc, "label": "PDF only",
               "checked": True, "at": 9000})
    assert [s["action"] for s in r.steps] == ["click", "check"]


# -- waiting for the person ----------------------------------------------------

def test_with_no_console_it_waits_for_the_panels_file_and_prints_no_prompt(tmp_path, monkeypatch):
    """The panel runs an app with its input closed. A live run found that
    input() raises ValueError there, not EOFError, and that the prompt had
    already been printed before it did."""
    from paperpull_core import recorder as mod
    monkeypatch.setattr(mod, "can_ask", lambda: False)
    said = []
    stop = tmp_path / ".stop-recording"

    def asked(*a, **k):
        raise AssertionError("it must not ask when nobody can answer")

    monkeypatch.setattr("builtins.input", asked)
    import threading
    threading.Timer(0.05, lambda: stop.write_text("stop", encoding="utf-8")).start()
    mod._wait_for_stop(FakePage(), stop, said.append)
    assert any("control panel" in s for s in said)
    assert not any("press Enter" in s.lower() for s in said)


def test_with_a_console_it_waits_for_enter(tmp_path, monkeypatch):
    from paperpull_core import recorder as mod
    monkeypatch.setattr(mod, "can_ask", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "")
    mod._wait_for_stop(FakePage(), tmp_path / "never-written", said := [].append)
    assert not any("control panel" in s for s in said.__self__)


@pytest.mark.parametrize("boom", [EOFError, OSError, ValueError, RuntimeError])
def test_a_console_that_turns_out_not_to_be_one_falls_back(tmp_path, monkeypatch, boom):
    from paperpull_core import recorder as mod
    monkeypatch.setattr(mod, "can_ask", lambda: True)

    def raiser(*a, **k):
        raise boom("no console after all")

    monkeypatch.setattr("builtins.input", raiser)
    stop = tmp_path / ".stop-recording"
    stop.write_text("stop", encoding="utf-8")
    said = []
    mod._wait_for_stop(FakePage(), stop, said.append)
    assert any("control panel" in s for s in said)


# -- the page is not to be trusted ---------------------------------------------
# The binding sits on window, so any script on the provider's page can call
# it, not only the listener the recorder installed. Found by auditing.

@pytest.mark.parametrize("payload", [
    None, "a string", 42, [], {"action": "eval"}, {"action": "click"},
    {"action": "click", "locator": "not a dict", "label": "x"},
    {"action": "click", "locator": {"how": ["a"], "role": {"b": 1}, "name": None},
     "label": "x", "at": "not a number"},
    {"action": "click", "locator": {"how": "role", "role": "link", "name": "x"},
     "label": "x", "tag": 99, "at": 1},
    {"action": "select", "locator": {"how": "id", "value": 1}, "option": [1, 2], "at": 1},
])
def test_a_malformed_payload_from_the_page_never_raises(payload):
    r, page = rec()
    page.fire(payload)
    assert json.dumps(r.report()), "the report must stay serializable"


def test_a_page_cannot_grow_the_file_without_limit():
    r, page = rec()
    for i in range(600):
        page.fire({"action": "click", "locator": {"how": "role", "role": "link",
                                                  "name": "L%d" % i},
                   "label": "L%d" % i, "at": i * 1000})
    assert len(r.steps) == 400
    for i in range(500):
        page.emit("response", FakeResponse("https://bank.example/a%d" % i, body={"i": i}))
    assert len(r.requests) == 300


def test_every_string_the_page_sends_is_cut_to_a_sane_length():
    r, page = rec()
    page.fire({"action": "select", "locator": {"how": "id", "value": "x" * 500},
               "label": "L" * 5000, "option": "O" * 5000, "at": 1})
    step = r.steps[0]
    assert len(step["label"]) <= 120
    assert len(step["option"]) <= 60
    assert len(step["locator"]["value"]) <= 80


def test_a_response_or_download_before_any_click_is_not_a_crash():
    r, page = rec()
    page.emit("response", FakeResponse("https://bank.example/api/x", body={"a": 1}))
    page.emit("download", type("D", (), {"suggested_filename": "x.pdf"})())
    page.emit("page", FakePage())
    assert r.steps == []
    assert r.requests[0]["step"] is None


def test_starting_or_stopping_twice_is_harmless():
    r, page = rec()
    r.start()
    assert len(page.bindings) == 1
    r.stop()
    assert r.stop()["kind"] == "paperpull-recording"


def _session(tmp_path, monkeypatch, owner, during_wait=None):
    """One whole record_session, with the wait for the person skipped."""
    import types
    from paperpull_core import recorder as mod
    def wait(page, stop, say):
        if during_wait is not None:
            during_wait(page)

    monkeypatch.setattr(mod, "_wait_for_stop", wait)
    said = []
    site = types.SimpleNamespace(is_safe_url=safe, looks_signed_out=lambda p: False)
    out = mod.record_session(FakePage(), site, tmp_path, provider="Bank",
                             owner=owner, say=said.append)
    return said, out


def test_with_no_owner_set_the_person_is_told_what_is_not_covered(tmp_path, monkeypatch):
    """A name leaves as its shape because it is not on the word list. One
    that is also an ordinary word is told apart only by being the owner's,
    and saying so beats implying a cover that is not there."""
    said, _ = _session(tmp_path, monkeypatch, owner="")
    assert any("unless it is also an ordinary" in s for s in said)


def test_with_an_owner_set_it_does_not_say_that(tmp_path, monkeypatch):
    said, _ = _session(tmp_path, monkeypatch, owner="Alex Morgan")
    assert not any("cannot be removed" in s for s in said)


@pytest.mark.parametrize(("label", "expected"), [
    ("June Bill", "aaaa aaaa"),
    ("Grant Will", "aaaaa aaaa"),
    ("June Price", "aaaa aaaaa"),
    ("June Field", "aaaa aaaaa"),
    ("June B. Will", "aaaa a. aaaa"),
    ("JUNE BILL", "aaaa aaaa"),
    ("Bill, June", "aaaa, aaaa"),
    ("June-Bill", "aaaa-aaaa"),
    ("View Bill", "View Bill"),
    ("View Statement", "View Statement"),
    ("View October Bill", "View October Bill"),
    ("Next Page", "Next Page"),
    ("Tax Forms", "Tax Forms"),
    ("October Statement", "October Statement"),
    ("Sign Out", "Sign Out"),
    ("Billing History", "Billing History"),
    ("My Account", "My Account"),
    ("Bill", "Bill"),
    ("June B Will", "aaaa a aaaa"),
    ("J.B. Will", "a.a. aaaa"),
    ("June-B-Will", "aaaa-a-aaaa"),
    ("(J. Will)", "(a. aaaa)"),
    ("June B.", "aaaa a."),
    ("April J. May", "aaaaa a. aaa"),
    ("AT&T Bill", "AT&a Bill"),
    ("View AT&T Bill", "View AT&a Bill"),
    ("PG&E Bill", "aa&a Bill"),
    ("E-Bill", "a-Bill"),
    ("Sunday, March 7, 2032", "Sunday, March 9, 9999"),
    ("April-June", "April-June"),
    ("March, April, May", "March, April, May"),
    ("Page A", "Page a"),
    ("Download statement", "Download statement"),
    ("Sign in", "Sign in"),
    ("View June bill", "View June bill"),
    ("Print Receipt", "Print Receipt"),
])
def test_recorded_control_text_masks_names(tmp_path, monkeypatch, label, expected):
    def record_steps(page):
        page.fire({"action": "select", "label": label, "option": label,
                   "locator": {"how": "role", "role": "combobox", "name": label}})
        page.fire({"action": "click", "label": label, "tag": "button",
                   "locator": {"how": "text", "value": label}})
        page.fire({"action": "click", "label": label,
                   "locator": {"how": "label", "value": label}})

    _, out = _session(tmp_path, monkeypatch, "", record_steps)

    report = json.loads(Path(out).read_text(encoding="utf-8"))
    select, text, accessible = report["steps"]
    assert select["label"] == select["option"] == select["locator"]["name"] == expected
    assert text["label"] == text["locator"]["value"] == expected
    assert accessible["label"] == accessible["locator"]["value"] == expected


@pytest.mark.parametrize("how", ["testid", "id", "name"])
@pytest.mark.parametrize(("value", "expected"), [
    ("June Bill", "aaaa aaaa"),
    ("holder-June-Bill", "holder-aaaa-aaaa"),
    ("June_Bill", "aaaa_aaaa"),
    ("view-statement", "view-statement"),
    ("Next-Page", "Next-Page"),
])
def test_recorded_markers_mask_names(tmp_path, monkeypatch, how, value, expected):
    def record_steps(page):
        page.fire({"action": "click", "label": "View Statement", "tag": "button",
                   "locator": {"how": how, "value": value}})

    _, out = _session(tmp_path, monkeypatch, "", record_steps)

    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["steps"][0]["locator"]["value"] == expected


@pytest.mark.parametrize(("name", "expected"), [
    ("June Bill.pdf", "aaaa aaaa.pdf"),
    ("Bill, June.pdf", "aaaa, aaaa.pdf"),
    ("View Statement.pdf", "View Statement.pdf"),
    ("October Statement.pdf", "October Statement.pdf"),
])
def test_recorded_download_names_mask_names(tmp_path, monkeypatch, name, expected):
    def record_steps(page):
        page.fire({"action": "click", "label": "Download", "tag": "button",
                   "locator": {"how": "role", "role": "button", "name": "Download"}})
        page.emit("download", type("D", (), {"suggested_filename": name})())

    _, out = _session(tmp_path, monkeypatch, "", record_steps)

    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["steps"][0]["effect"]["download_name"] == expected


def test_the_warning_says_a_masked_label_is_masked(tmp_path, monkeypatch):
    def record_steps(page):
        page.fire({"action": "click", "label": "June Will", "tag": "button",
                   "locator": {"how": "role", "role": "button", "name": "June Will"}})

    said, _ = _session(tmp_path, monkeypatch, "", record_steps)

    warned = [s for s in said if '"June Will"' in s]
    assert warned and all("masked in the recording" in s for s in warned)
    assert not any("replace it" in s for s in warned)


@pytest.mark.parametrize("word", ["Steps", "Click", "Action", "Json"])
def test_record_keeps_its_fields_and_actions(tmp_path, monkeypatch, word):
    def record_one_step(page):
        page.fire({"action": "click", "locator": {"how": "role", "role": "button"},
                   "label": f"Alex {word}"})
        page.emit("response", FakeResponse("https://bank.example/list", body={word: 1}))

    _, out = _session(tmp_path, monkeypatch, f"Alex {word}", record_one_step)

    report = json.loads(Path(out).read_text(encoding="utf-8"))
    step, = report["steps"]
    assert step["action"] == "click"
    assert step["label"] == "aaaa " + "a" * len(word)
    request, = report["requests"]
    assert request["type"] == "json"
    assert request["shape"] == {"a" * len(word): "int"}


@pytest.mark.parametrize("owner", ["Alex Role-Smith", "Alex Unresolved"])
def test_a_one_character_key_falls_back_to_a_way_of_finding_it_the_owner_does_not_hide(
        tmp_path, monkeypatch, owner):
    def record_one_key(page):
        page.fire({"action": "click", "label": "",
                   "locator": {"how": "id", "value": "Q", "role": "button"}})
        page.fire({"action": "click", "label": "",
                   "locator": {"how": "id", "value": "R"}})

    _, out = _session(tmp_path, monkeypatch, owner, record_one_key)

    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert [s["locator"]["how"] for s in report["steps"]] == ["role", "unresolved"]
    assert all("value" not in s["locator"] for s in report["steps"])


def test_record_masks_the_announced_path(tmp_path, monkeypatch):
    folder = tmp_path / "June Price"
    said, _ = _session(folder, monkeypatch, "June Price")

    assert (folder / "recording.json").is_file()
    assert f"Wrote {tmp_path / '[name] [name]' / 'recording.json'}" in said


def test_a_session_says_to_check_the_file_before_attaching_it(tmp_path, monkeypatch):
    from paperpull_core import recorder as mod
    stop = mod.Recorder.stop

    def one_step(self):
        report = stop(self)
        report["steps"] = [{"kind": "click"}]
        return report

    monkeypatch.setattr(mod.Recorder, "stop", one_step)
    said, out = _session(tmp_path, monkeypatch, owner="Alex Morgan")
    assert Path(out) == tmp_path / "recording.json"
    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["kind"] == "paperpull-recording"
    assert "Read this through before attaching it anywhere." in report["note"]
    assert "Check the file for private details" in said[0]
    printed = " ".join(said)
    check = printed.index("your name, account numbers, addresses or amounts")
    warning = printed.index("PaperPull hides what it can, but it can miss some.")
    attach = printed.index("Then attach it to the provider's issue on GitHub.")
    assert check < warning < attach
    assert "Remove or hide" in printed[warning:attach]
    assert not any("Nothing was recorded" in s for s in said)


def test_a_session_keeps_words_registered_before_it_starts(tmp_path, monkeypatch):
    set_private_words(["April Bill"])

    def make_a_step(page, *_):
        page.fire({"action": "click", "label": "April Bill June Price",
                   "locator": {"how": "role", "role": "button",
                               "name": "April Bill June Price"}, "at": 1})

    site = type("Site", (), {"is_safe_url": staticmethod(safe)})
    monkeypatch.setattr(recorder, "_wait_for_stop", make_a_step)
    out = record_session(FakePage(), site, tmp_path, owner="June Price", say=lambda *_: None)
    report = json.loads(Path(out).read_text(encoding="utf-8"))
    assert report["steps"][0]["label"] == "aaaaa aaaa aaaa aaaaa"


def test_an_empty_session_says_so_and_is_not_called_saved(tmp_path, monkeypatch):
    """The file is written, so the person can see it is empty, but the app
    is told nothing was recorded and ends with NOTHING_RECORDED, so the
    panel never says a recording was saved."""
    said, out = _session(tmp_path, monkeypatch, owner="Alex Morgan")
    assert out is None
    assert any("Nothing was recorded" in s for s in said)
    assert not any("attach" in s for s in said)


def test_a_session_refuses_and_writes_nothing_on_a_sign_in_page(tmp_path, monkeypatch):
    import types
    from paperpull_core import recorder as mod
    said = []
    site = types.SimpleNamespace(is_safe_url=safe, looks_signed_out=lambda p: False)
    out = mod.record_session(FakePage(passwords=1), site, tmp_path,
                             provider="Bank", owner="", say=said.append)
    assert out is None
    assert not list(tmp_path.iterdir()), "nothing may be written when it refuses"
    assert any("Not recording" in s for s in said)


def test_a_huge_response_body_is_not_fetched_while_the_person_is_clicking():
    """Reading a body is a round trip to the browser. A megabyte-sized
    transaction list has the same shape as a small one, so it is not worth
    the pause."""
    r, page = rec()
    big = FakeResponse("https://bank.example/api/all", body={"rows": [1]})
    big.headers["content-length"] = str(9_000_000)
    big.json = lambda: (_ for _ in ()).throw(AssertionError("must not read it"))
    page.emit("response", big)
    assert r.requests[0]["shape"] == "not read, too large"


def test_a_normal_response_body_is_still_read():
    r, page = rec()
    small = FakeResponse("https://bank.example/api/x", body={"a": 1})
    small.headers["content-length"] = "120"
    page.emit("response", small)
    assert r.requests[0]["shape"] == {"a": "int"}


# ---------------------------------------------------------------------------
# Reading the file back, before it goes anywhere
#
# The bar here is different from the rest of the module. A check that shouts
# at every year in a statement list is a check nobody reads, and one that
# says nothing at all is worse than not having it.
# ---------------------------------------------------------------------------

def a_report(**kw):
    r = {"kind": "paperpull-recording", "provider": "Testco",
         "recorded_at": "2026-09-22T10:00:00", "steps": [], "requests": [],
         "dropped": {}, "note": "Typed values are never captured."}
    r.update(kw)
    return r


def a_step(**kw):
    s = {"i": 0, "action": "click", "label": "", "at": 1,
         "locator": {"how": "role", "role": "link", "name": "Statements"},
         "effect": {"requests": 0}}
    s.update(kw)
    return s


def named(value, how="role"):
    loc = {"how": how, "role": "link", "name": value} if how == "role" \
        else {"how": how, "value": value}
    return a_report(steps=[a_step(locator=loc)])


def test_a_year_is_not_flagged():
    """A statement list is nothing but years. Flagging every one of them
    buries the single number that matters."""
    r = a_report(steps=[a_step(action="select", option="2024",
                               locator={"how": "label", "value": "Year"})])
    assert not any("2024" in c for c in concerns(r))


def test_a_number_that_is_not_a_year_is_flagged():
    assert any("48213" in c for c in concerns(named("Account 48213")))


def test_a_six_digit_number_is_not_flagged_here():
    """Redaction already took it, so seeing one would mean redaction ran
    and this is reporting on its own output. The check below covers that."""
    assert not any("123456" in c for c in concerns(named("Account [REDACTED]")))


def test_our_own_timestamp_is_never_a_concern():
    assert not any("recorded_at" in c for c in concerns(a_report()))


def test_our_own_note_is_never_a_concern():
    r = a_report(note="Typed values are never captured. Read this through.")
    assert not any(c.startswith("note") for c in concerns(r))


def test_an_email_that_slipped_through_is_flagged():
    assert any("email" in c for c in concerns(named("ada@example.test", "text")))


def test_a_street_address_is_flagged():
    r = named("1600 Pennsylvania Ave", "text")
    assert any("street address" in c for c in concerns(r))


def test_a_control_name_that_looks_like_a_name_is_not_flagged():
    """Sites label things Bill History and Account Summary all day."""
    for name in ("Bill History", "Account Summary", "View Statements",
                 "Payment History", "Tax Documents", "Order Details"):
        assert not any(name in c for c in concerns(named(name))), name


def test_a_person_shaped_name_is_flagged():
    """The one thing redaction cannot take when no owner is configured."""
    assert any("Alex Morgan" in c for c in concerns(named("Alex Morgan")))


def test_something_the_word_list_would_have_shaped_is_flagged():
    """A word off the list, or a digit, should never be in the file as it
    was. If one is, it got there without going through the list, which is
    a bug, or the file was written before there was one."""
    r = named("Balance $1,204.55", "text")
    assert any("not on the fixed list" in c for c in concerns(r))


def test_a_clean_recording_raises_nothing():
    assert concerns(a_report()) == []


def test_one_finding_is_one_sentence_however_often_it_appears():
    """An account number in forty rows is one thing to fix. Forty lines
    saying so is a wall of text that gets skipped."""
    s = a_step(locator={"how": "role", "role": "link", "name": "Account 48213"})
    r = a_report(steps=[s, dict(s, i=1), dict(s, i=2)])
    said = concerns(r)
    assert len(said) == 1
    assert "steps[0].locator.name (and 2 other places)" in said[0]


def test_two_places_reads_as_one_other_place():
    s = a_step(locator={"how": "role", "role": "link", "name": "Account 48213"})
    said = concerns(a_report(steps=[s, dict(s, i=1)]))
    assert "(and 1 other place)" in said[0]


def test_two_different_findings_are_two_sentences():
    r = a_report(steps=[
        a_step(locator={"how": "role", "role": "link", "name": "Account 48213"}),
        a_step(i=1, locator={"how": "text", "value": "ada@example.test"})])
    assert len(concerns(r)) == 2


def test_a_file_nested_beyond_all_reason_does_not_run_out_of_stack():
    """Running out of stack while checking a file for private data would
    fail in the one direction that matters."""
    deep = "the bottom"
    for _ in range(400):
        deep = {"x": deep}
    assert concerns(a_report(steps=[a_step(effect=deep)])) == []


def test_the_tester_is_told_what_to_look_at_without_a_maintainer_tool(tmp_path):
    """The console points out possible personal details in the recording."""
    import threading

    said = []
    page = FakePage()
    page.url = "https://bank.example/documents"

    class Site:
        is_safe_url = staticmethod(safe)

    # A name made of words a name may keep is the one kind the list lets
    # through, and pointing at it is what this check is still for.
    def click_then_stop():
        page.fire({"action": "click", "at": 1, "label": "June Field",
                   "locator": {"how": "role", "role": "button",
                               "name": "June Field"}})
        (tmp_path / ".stop-recording").write_text("stop", encoding="utf-8")

    threading.Timer(0.05, click_then_stop).start()
    out = record_session(page, Site, tmp_path, provider="Testco", owner="",
                         say=said.append)

    printed = " ".join(said)
    assert re.search(r"Check the recording for \d+ possible personal details?\.", printed)
    assert "June Field" in printed
    assert printed.index("June Field") < printed.index("Then attach it to the provider's issue on GitHub.")
    assert json.loads(Path(out).read_text(encoding="utf-8"))["steps"]


def test_a_clean_recording_does_not_warn_the_tester(tmp_path):
    import threading

    said = []
    page = FakePage()
    page.url = "https://bank.example/documents"

    class Site:
        is_safe_url = staticmethod(safe)

    def click_then_stop():
        page.fire({"action": "click", "at": 1, "label": "Statements",
                   "locator": {"how": "role", "role": "link",
                               "name": "Statements"}})
        (tmp_path / ".stop-recording").write_text("stop", encoding="utf-8")

    threading.Timer(0.05, click_then_stop).start()
    record_session(page, Site, tmp_path, provider="Testco", owner="",
                   say=said.append)
    assert "Check the recording for" not in " ".join(said)

# ---------------------------------------------------------------------------
# Which tab a recording watches
#
# Found by running --record against a real provider rather than by a test.
# An app that attaches to a running browser hands out a FRESH page in the
# signed-in context, which is right for a download run and useless for a
# recording, and every recording refused with "this is not a page on the
# provider's own site" while the person stared at the tab that was.
# ---------------------------------------------------------------------------

class _Tab:
    def __init__(self, url, context=None):
        self.url = url
        self.context = context
        self.fronted = False

    def is_closed(self):
        return False

    def bring_to_front(self):
        self.fronted = True


class _Ctx:
    def __init__(self, *tabs):
        self.pages = list(tabs)
        for tab in tabs:
            tab.context = self


def test_a_blank_work_page_gives_way_to_the_providers_tab():
    blank = _Tab("about:blank")
    theirs = _Tab("https://bank.example/documents")
    _Ctx(theirs, blank)
    assert page_to_watch(blank, safe) is theirs


def test_a_page_already_on_the_provider_is_kept():
    theirs = _Tab("https://bank.example/documents")
    other = _Tab("https://bank.example/help")
    _Ctx(theirs, other)
    assert page_to_watch(theirs, safe) is theirs


def test_the_most_recently_opened_provider_tab_wins():
    """Two tabs on the provider means the person opened a second one, and
    the second one is where they are."""
    blank = _Tab("about:blank")
    first = _Tab("https://bank.example/home")
    second = _Tab("https://bank.example/statements")
    _Ctx(first, second, blank)
    assert page_to_watch(blank, safe) is second


def test_with_no_provider_tab_the_given_page_is_kept():
    """So the refusal describes the situation honestly rather than
    pointing at somebody's unrelated tab."""
    blank = _Tab("about:blank")
    elsewhere = _Tab("https://example.test/news")
    _Ctx(elsewhere, blank)
    assert page_to_watch(blank, safe) is blank


def test_a_closed_tab_is_not_chosen():
    blank = _Tab("about:blank")
    gone = _Tab("https://bank.example/statements")
    gone.is_closed = lambda: True
    _Ctx(gone, blank)
    assert page_to_watch(blank, safe) is blank


def test_a_context_that_cannot_be_read_does_not_raise():
    class _Broken:
        url = "about:blank"

        @property
        def context(self):
            raise RuntimeError("detached")

    p = _Broken()
    assert page_to_watch(p, safe) is p


def test_a_tab_whose_url_raises_is_skipped_not_fatal():
    class _Odd(_Tab):
        @property
        def url(self):
            raise RuntimeError("gone")

        @url.setter
        def url(self, v):
            pass

    blank = _Tab("about:blank")
    odd = _Odd("x")
    good = _Tab("https://bank.example/statements")
    _Ctx(odd, good, blank)
    assert page_to_watch(blank, safe) is good


def test_record_session_switches_and_says_so(tmp_path):
    import threading

    said = []
    blank = FakePage()
    blank.url = "about:blank"
    theirs = FakePage()
    theirs.url = "https://bank.example/statements"
    ctx = _Ctx(theirs, blank)
    blank.context = ctx
    theirs.context = ctx
    theirs.bring_to_front = lambda: said.append("fronted")

    class Site:
        is_safe_url = staticmethod(safe)

    def click_then_stop():
        theirs.fire({"action": "click", "at": 1, "label": "Statements",
                     "locator": {"how": "role", "role": "link",
                                 "name": "Statements"}})
        (tmp_path / ".stop-recording").write_text("stop", encoding="utf-8")

    threading.Timer(0.05, click_then_stop).start()
    out = record_session(blank, Site, tmp_path, provider="Bank", owner="",
                         say=said.append)

    printed = " ".join(str(s) for s in said)
    assert "bank.example" in printed
    assert "fronted" in said
    # and the step it recorded came from the person's tab, not the blank one
    assert json.loads(Path(out).read_text(encoding="utf-8"))["steps"]

# ---------------------------------------------------------------------------
# Surviving a navigation, and the print button
#
# The first real recording, against Costco, caught two clicks and then
# sixty-six seconds of nothing, because the first click navigated. And the
# site's Print Receipt did nothing at all while recording, because a
# download run replaces window.print on the whole context.
# ---------------------------------------------------------------------------

def test_the_capture_is_armed_for_every_future_document():
    """Putting it back when a navigation is noticed cannot work and did
    not. A click that navigates takes the listeners with it, and the
    notice arrives, if at all, after the next page is already up."""
    page = FakePage()
    Recorder(page, is_safe_url=safe).start()
    assert page.init_scripts, "nothing was armed for the next document"
    armed = page.init_scripts[0]
    assert "addEventListener" in armed
    assert "__ppRecorderPost" in armed, "the binding name was not baked in"


def test_what_is_armed_is_the_same_script_that_is_installed_now():
    page = FakePage()
    Recorder(page, is_safe_url=safe).start()
    assert "__ppRecorderInstalled" in page.init_scripts[0]
    assert page.evaluated, "the document already here was not armed"


def test_nothing_is_recorded_after_stop():
    """An init script cannot be taken off a page, so a navigation after
    Stop arms the new document too."""
    r, page = rec()
    page.fire({"action": "click", "at": 1, "label": "Statements",
               "locator": {"how": "role", "role": "link", "name": "Statements"}})
    r.stop()
    page.fire({"action": "click", "at": 9999, "label": "Something after",
               "locator": {"how": "role", "role": "link", "name": "After"}})
    assert len(r.steps) == 1
    assert r.steps[0]["locator"]["name"] == "Statements"


def test_the_capture_script_puts_the_real_print_back():
    """Every app replaces window.print on the whole context so a download
    run can keep the print HTML. During a recording that makes the site's
    own Print button do nothing at all."""
    assert "__paperpullOriginalPrint" in _CAPTURE_JS
    assert "realPrint.apply" in _CAPTURE_JS


def test_a_print_is_an_effect_of_the_step_before_it():
    """Nobody clicks "print". They click a control and the page prints."""
    r, page = rec()
    page.fire({"action": "click", "at": 1, "label": "Print Receipt",
               "locator": {"how": "role", "role": "link", "name": "Print Receipt"}})
    page.fire({"action": "print", "at": 2})
    assert len(r.steps) == 1
    assert r.steps[0]["effect"]["printed"] is True


def test_a_print_before_any_step_is_counted_not_lost():
    r, page = rec()
    page.fire({"action": "print", "at": 1})
    assert r.steps == []
    assert r.dropped["print_without_step"] == 1


def test_a_print_does_not_become_a_step_of_its_own():
    r, page = rec()
    page.fire({"action": "print", "at": 1})
    page.fire({"action": "click", "at": 2, "label": "Close",
               "locator": {"how": "role", "role": "button", "name": "Close"}})
    assert [s["action"] for s in r.steps] == ["click"]


def test_waiting_uses_the_browsers_timer_so_the_page_is_heard():
    """Playwright's sync API dispatches what the page sends only while
    this thread is inside a Playwright call. A thread parked in sleep()
    hears no navigation and reads no response body."""
    import inspect
    from paperpull_core import recorder as mod
    src = inspect.getsource(mod._wait_for_stop)
    assert "page.wait_for_timeout" in src
    assert "input()" in src and "threading.Thread" in src


# -- 5. the shape of the page, and nothing on it -------------------------------

from paperpull_core.recorder import (  # noqa: E402
    STRUCTURE_ATTRS, STRUCTURE_ROLES, STRUCTURE_TAGS, clean_structure)

_CLICK = {"action": "click", "label": "Statements", "at": 1,
          "locator": {"how": "role", "role": "link", "name": "Statements"}}


def _shape(root, **kw):
    out = {"root": root, "nodes": 1, "truncated": False}
    out.update(kw)
    return out


def test_a_shape_the_page_invented_comes_out_as_words_from_our_lists():
    """The binding is on window, so any script on the provider's page can
    send a step with a shape of its own making. Every field is rebuilt
    from the lists, so a string the page chose has nowhere to land."""
    hostile = _shape({
        "tag": "Jane Doe 4111", "role": "account 8421997301",
        "attrs": ["data-member-8421997301", "aria-label", {"x": 1}, 7],
        "data_other": "lots", "other_attrs": -4, "child_count": 10**12,
        "visible": "yes", "text": 1, "target": "true", "shadow": ["x"],
        "secret": "4111 1111 1111 1111",
        "children": [{"tag": "script", "value": "hunter2"}, "a string", None],
    }, nodes="many", truncated="no")
    got = clean_structure(hostile)
    body = json.dumps(got)
    for leak in ("Jane", "4111", "8421997301", "hunter2", "lots", "secret",
                 "a string", "yes"):
        assert leak not in body, leak
    root = got["root"]
    assert root["tag"] == "other" and root["role"] == "other"
    assert root["attrs"] == ["aria-label"]
    assert root["other_attrs"] == 0 and root["visible"] is False
    assert "text" not in root and "target" not in root and "shadow" not in root
    assert root["children"] == [{"tag": "script", "attrs": [],
                                 "visible": False}]
    # "target": "true" is a string, so no node is the control, and a
    # shape with no control in it says it was cut whatever it claimed
    assert got["truncated"] is True


def test_the_page_and_the_check_use_the_same_lists():
    """Written into the capture script from these sets, so a word allowed
    in the page is a word allowed here and the other way round."""
    for word in ("data-testid", "aria-controls", "tabpanel", "tbody"):
        assert json.dumps(word) in _CAPTURE_JS
    assert "__SHAPE_" not in _CAPTURE_JS
    assert "data-testid" in STRUCTURE_ATTRS and "tabpanel" in STRUCTURE_ROLES
    assert "custom" in STRUCTURE_TAGS and "other" in STRUCTURE_TAGS


def test_the_capture_script_takes_attribute_names_and_never_their_values():
    body = _CAPTURE_JS[_CAPTURE_JS.index("const shapeOf"):
                       _CAPTURE_JS.index("const send")]
    assert "getAttributeNames()" in body
    assert "innerText" not in body and "textContent" not in body
    assert ".value" not in body and "href" not in body.replace(
        '"href"', "")
    assert "attributes[" not in body and ".attributes" not in body


def test_a_shape_that_goes_on_for_ever_is_cut_and_says_so():
    node = {"tag": "div", "children": []}
    deep = node
    for _ in range(500):
        child = {"tag": "div", "children": []}
        deep["children"].append(child)
        deep = child
    got = clean_structure(_shape(node))
    assert got["truncated"] is True

    wide = {"tag": "ul", "children": [{"tag": "li"} for _ in range(5000)]}
    got = clean_structure(_shape(wide))
    assert got["truncated"] is True
    assert len(got["root"]["children"]) <= 26
    assert got["nodes"] <= 500


def test_a_step_carries_its_shape_and_a_long_recording_stops_adding_them():
    r, page = rec()
    for i in range(100):
        page.fire(dict(_CLICK, at=i * 1000, label="L%d" % i,
                       locator={"how": "role", "role": "link",
                                "name": "L%d" % i},
                       structure=_shape({"tag": "a", "target": True})))
    shaped = [s for s in r.steps if "structure" in s]
    assert len(shaped) == 80
    assert r.dropped["structure"] == 20
    assert shaped[0]["structure"]["root"] == {"tag": "a", "attrs": [],
                                              "visible": False,
                                              "target": True}


def test_a_shape_that_will_not_clean_up_costs_the_shape_not_the_step():
    r, page = rec()
    page.fire(dict(_CLICK, structure="not a shape"))
    page.fire(dict(_CLICK, at=5000, structure={"root": ["no"]}))
    assert len(r.steps) == 2
    assert all("structure" not in s for s in r.steps)


def test_a_page_cannot_write_into_the_file_through_the_time():
    """The binding is on window, and at was copied as it came."""
    r, page = rec()
    page.fire(dict(_CLICK, at="acct 4111 1111 1111 1111 $9,301.22"))
    page.fire(dict(_CLICK, at=float("inf"), label="Other",
                   locator={"how": "role", "role": "link", "name": "Other"}))
    body = json.dumps(r.report())
    assert "4111" not in body and "9,301" not in body
    assert r.steps[0]["at"] is None


def test_an_infinite_count_costs_nothing_but_itself():
    got = clean_structure(_shape({"tag": "ul", "target": True,
                                  "child_count": float("inf")}))
    assert got is not None and got["root"]["child_count"] == 0


def test_a_shape_that_never_reached_the_control_says_it_was_cut():
    got = clean_structure(_shape({"tag": "body", "children": [
        {"tag": "div"}]}))
    assert got["truncated"] is True


# -- a Stop from the panel, whenever it comes (#373) -----------------------------

class _TickingPage(FakePage):
    """A page that counts the recorder's waits, and does what `on_tick`
    says on a given one. A wait that goes on too long ends the recording as
    Ctrl+C would, so a test that never stops fails rather than hangs."""

    def __init__(self, on_tick=None):
        super().__init__("https://bank.example/documents")
        self.ticks = 0
        self.on_tick = on_tick or {}

    def wait_for_timeout(self, ms):
        self.ticks += 1
        if self.ticks in self.on_tick:
            self.on_tick[self.ticks]()
        if self.ticks > 50:
            raise KeyboardInterrupt


def _record(tmp_path, monkeypatch, page, during_start=None):
    """Record on `page` with no console, as the panel runs it, and say how
    many waits passed before the recording stopped."""
    monkeypatch.setattr(recorder, "can_ask", lambda: False)
    if during_start is not None:
        real_start = Recorder.start

        def start(self):
            real_start(self)
            during_start()

        monkeypatch.setattr(Recorder, "start", start)

    class Site:
        is_safe_url = staticmethod(safe)

    record_session(page, Site, tmp_path, provider="Testco", owner="",
                   say=lambda *a: None)
    return page.ticks


def _panel_run(monkeypatch, run="00000000000000b2"):
    """Record as the panel starts a recording, told its id, and return the
    file its Stop is written to."""
    monkeypatch.setenv(recorder.RECORDING_ENV, run)
    return ".stop-recording-" + run


def _press(path):
    return lambda: path.write_text("stop\n", encoding="utf-8")


def test_a_stop_pressed_before_the_recording_starts_ends_it(tmp_path, monkeypatch):
    stop = tmp_path / _panel_run(monkeypatch)
    _press(stop)()
    assert _record(tmp_path, monkeypatch, _TickingPage()) == 0
    assert not stop.exists(), "the recording removes its own Stop once it has acted on it"


def test_a_stop_pressed_while_the_recording_starts_is_not_lost(tmp_path, monkeypatch):
    """Stop shows while the run still says Starting, and may be pressed
    before start() has returned. Nothing removes it before it is read."""
    stop = tmp_path / _panel_run(monkeypatch)
    assert _record(tmp_path, monkeypatch, _TickingPage(), during_start=_press(stop)) == 0
    assert not stop.exists()


def test_a_stop_pressed_after_the_recording_starts_ends_it(tmp_path, monkeypatch):
    stop = tmp_path / _panel_run(monkeypatch)
    assert _record(tmp_path, monkeypatch, _TickingPage({1: _press(stop)})) == 1
    assert not stop.exists()


def test_a_late_stop_for_an_earlier_recording_does_not_end_the_next(tmp_path, monkeypatch):
    """A Stop sent for the last recording can land while the next one
    starts, or be left from it. It is that one's file, so this one goes on
    until its own Stop comes, and leaves the other where it is."""
    stop = tmp_path / _panel_run(monkeypatch)
    earlier = tmp_path / ".stop-recording-00000000000000b1"
    _press(earlier)()
    page = _TickingPage({3: _press(stop)})
    assert _record(tmp_path, monkeypatch, page, during_start=_press(earlier)) == 3
    assert earlier.exists() and not stop.exists()


def test_two_accounts_sharing_a_folder_each_end_only_on_their_own_stop(tmp_path, monkeypatch):
    """Two accounts of one app share its Diagnostics folder. A Stop for one,
    pressed and waiting there, neither ends the other nor is removed by the
    other starting, so the first still ends when it gets to it."""
    first = tmp_path / ".stop-recording-00000000000000a1"
    _press(first)()
    stop = tmp_path / _panel_run(monkeypatch)
    assert _record(tmp_path, monkeypatch, _TickingPage({2: _press(stop)})) == 2
    assert first.exists(), "the first account's Stop is still there for it"
    monkeypatch.setenv(recorder.RECORDING_ENV, "00000000000000a1")
    assert _record(tmp_path, monkeypatch, _TickingPage()) == 0
    assert not first.exists()


def test_a_terminal_recording_removes_its_stop_so_the_next_is_not_ended_at_once(tmp_path, monkeypatch):
    """A recording with no id answers the plain file. It removes it once it
    has acted on it, so the next recording in that folder waits again."""
    monkeypatch.delenv(recorder.RECORDING_ENV, raising=False)
    stop = tmp_path / ".stop-recording"
    assert _record(tmp_path, monkeypatch, _TickingPage({2: _press(stop)})) == 2
    assert not stop.exists()
    assert _record(tmp_path, monkeypatch, _TickingPage({4: _press(stop)})) == 4


def test_a_terminal_recording_clears_a_stop_left_by_an_interrupted_run(tmp_path, monkeypatch):
    """A run that was interrupted can leave the plain file behind. A
    terminal recording has no panel Stop to lose, so it clears that file
    before it starts and waits for its own Stop, which still counts when it
    comes during start()."""
    monkeypatch.delenv(recorder.RECORDING_ENV, raising=False)
    stop = tmp_path / ".stop-recording"
    _press(stop)()
    assert _record(tmp_path, monkeypatch, _TickingPage({3: _press(stop)})) == 3
    assert not stop.exists()
    _press(stop)()
    assert _record(tmp_path, monkeypatch, _TickingPage(), during_start=_press(stop)) == 0
    assert not stop.exists()


def test_a_panel_recording_leaves_a_plain_stop_alone(tmp_path, monkeypatch):
    plain = tmp_path / ".stop-recording"
    _press(plain)()
    stop = tmp_path / _panel_run(monkeypatch)
    assert _record(tmp_path, monkeypatch, _TickingPage({2: _press(stop)})) == 2
    assert plain.exists()


def test_a_panel_stop_does_not_end_a_terminal_recording(tmp_path, monkeypatch):
    monkeypatch.delenv(recorder.RECORDING_ENV, raising=False)
    panel = tmp_path / ".stop-recording-00000000000000b2"
    _press(panel)()
    stop = tmp_path / ".stop-recording"
    assert _record(tmp_path, monkeypatch, _TickingPage({2: _press(stop)})) == 2
    assert panel.exists()


@pytest.mark.parametrize("run", ["../x", "b2/../../x", "not hex", "B2", ""])
def test_an_id_that_is_not_the_panels_never_names_a_file_elsewhere(tmp_path, monkeypatch, run):
    monkeypatch.setenv(recorder.RECORDING_ENV, run)
    assert recorder.stop_file_for(tmp_path) == tmp_path / ".stop-recording"


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this system")
def test_a_fifo_at_the_stop_path_is_never_read_and_never_ends_the_recording(tmp_path, monkeypatch):
    """Opening a FIFO to read it blocks until something writes to it, which
    would hold the recording for good. Only a regular file is a Stop."""
    stop = tmp_path / _panel_run(monkeypatch)
    os.mkfifo(stop)

    def press():
        stop.unlink()
        _press(stop)()

    assert _record(tmp_path, monkeypatch, _TickingPage({3: press})) == 3
    assert not stop.exists()
