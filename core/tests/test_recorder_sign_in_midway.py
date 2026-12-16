"""A recording never reads what a sign-in sends, or what comes back (#350).

Record refuses to start on a page with a password field. A session that
ended while it ran, and a person who signed in again in the same tab or in
one the provider opened, had the sign-in's JSON read for the names of its
fields. No value was written, but PaperPull is never to read a password.
These drive Chromium with made-up pages. The last ones ask the address rule
on its own.
"""
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import recorder  # noqa: E402

HOST = "https://example.test"
CANARY = "Zorvexquill7"

SEND = """function send(to) { return fetch(to, {method: "POST",
  headers: {"content-type": "application/json"},
  body: JSON.stringify({username: "u", password: "%s", year: 2031})}); }""" % CANARY
FORM = '<input id="pin" type="password">'

PAGES = {
    "/docs": "<button id=list onclick=\"send('/api/documents')\">Show</button>"
             "<a id=open href=/welcome target=_blank>Open</a>",
    # An address that says nothing, so only the password field does.
    "/welcome": FORM + "<button id=go onclick=\"send('/api/session')\">Go</button>",
    # The form goes away as the button is pressed, before the request is seen.
    "/quick": FORM + "<button id=go onclick=\"document.getElementById('pin').remove();"
              "send('/api/session')\">Go</button>",
    # A token fetched by the page that shows the form.
    "/asks": FORM + "<button id=go onclick=\"fetch('/api/session')\">Go</button>",
    # A code sent as its last digit arrives, from a field that then goes.
    "/code": "<input id=pin autocomplete=one-time-code><script>"
             "const f = document.getElementById('pin'); f.addEventListener('input', () => {"
             "if (f.value.length === 6) { f.remove(); send('/api/session'); } });</script>",
    "/codes": "<input id=pin name=otp><button id=go onclick=\""
              "document.getElementById('pin').remove();send('/api/session')\">Go</button>",
    "/file": FORM + "<button id=go onclick=\"document.getElementById('pin').remove();"
             "send('/api/session')\">Go</button><a id=file href=/nothing>File</a>",
    "/framed": "<iframe src=/welcome></iframe>",
    # The first step of a sign-in, with no password field yet.
    "/login": "<button id=go onclick=\"send('/api/session')\">Next</button>",
    "/kept": "<div style=display:none>%s</div>"
             "<button id=list onclick=\"send('/api/documents')\">Show</button>" % FORM,
}


def _route(route):
    path = urlsplit(route.request.url).path
    if path == "/nothing":
        # A download, so the document stays as it is.
        route.fulfill(status=200, content_type="application/octet-stream",
                      headers={"Content-Disposition": "attachment; filename=a.bin"}, body="a")
    elif path.startswith("/api/"):
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"documents": [{"id": CANARY}]}))
    else:
        route.fulfill(status=200, content_type="text/html",
                      body="<script>%s</script>%s" % (SEND, PAGES.get(path, "")))


@pytest.fixture()
def context():
    pw = pytest.importorskip("playwright.sync_api")
    try:
        driver = pw.sync_playwright().start()
        browser = driver.chromium.launch(headless=True)
    except Exception as e:
        pytest.skip("no browser to drive: %s" % e)
    ctx = browser.new_context()
    ctx.route("**/*", _route)
    yield ctx
    browser.close()
    driver.stop()


def _start(ctx, path="/docs", **kw):
    page = ctx.new_page()
    page.goto(HOST + path)
    rec = recorder.Recorder(page, provider="Testco",
                            is_safe_url=lambda u: (u or "").startswith(HOST + "/"), **kw)
    rec.start()
    return page, rec


def _press(page, where, what="#go"):
    with page.expect_response("**/api/**"):
        where.click(what)
    page.wait_for_timeout(300)


def _unread(report, method="POST"):
    (entry,) = report["requests"]
    assert entry["shape"] == recorder.NOT_READ and entry["method"] == method
    assert not {"post_keys", "post_items", "operation"} & set(entry)
    assert report["dropped"]["sign_in_request"] == 1
    assert CANARY.lower() not in json.dumps(report).lower()


@pytest.fixture()
def bodies_read(monkeypatch):
    seen = []
    real = recorder.Recorder._describe_body
    monkeypatch.setattr(recorder.Recorder, "_describe_body",
                        lambda self, body, entry: (seen.append(body), real(self, body, entry))[1])
    return seen


def test_an_ordinary_request_is_still_described(context, bodies_read):
    page, rec = _start(context)
    _press(page, page, "#list")
    report = rec.stop()
    (entry,) = report["requests"]
    assert "post_keys" in entry and entry["shape"] != recorder.NOT_READ
    assert "sign_in_request" not in report["dropped"] and len(bodies_read) == 1


@pytest.mark.parametrize("path", ["/welcome", "/login"])
def test_a_sign_in_in_the_same_tab_is_not_read(context, bodies_read, path):
    page, rec = _start(context)
    page.goto(HOST + path)
    _press(page, page)
    _unread(rec.stop())
    assert bodies_read == []


def test_a_sign_in_in_a_tab_the_provider_opened_is_not_read(context, bodies_read):
    page, rec = _start(context)
    with page.expect_popup() as opened:
        page.click("#open")
    tab = opened.value
    tab.wait_for_selector("#go")
    _press(tab, tab)
    _unread(rec.stop())
    assert bodies_read == []


def test_a_sign_in_in_a_frame_is_not_read(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/framed")
    page.frame_locator("iframe").locator("#go").wait_for()
    _press(page, page.frames[1])
    _unread(rec.stop())
    assert bodies_read == []


def test_a_form_that_goes_away_as_it_is_sent_is_not_read(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/quick")
    page.fill("#pin", CANARY)
    _press(page, page)
    _unread(rec.stop())
    assert bodies_read == []


def test_what_a_sign_in_page_fetches_is_not_read(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/asks")
    _press(page, page)
    _unread(rec.stop(), "GET")


def test_a_code_sent_at_its_last_digit_is_not_read(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/code")
    page.focus("#pin")
    with page.expect_response("**/api/**"):
        page.keyboard.type("123456")
    page.wait_for_timeout(300)
    _unread(rec.stop())
    assert bodies_read == []


@pytest.mark.parametrize("path, first", [("/codes", None), ("/file", "#file")])
def test_a_typed_secret_holds_until_another_document_is_there(context, bodies_read, path, first):
    page, rec = _start(context)
    page.goto(HOST + path)
    page.fill("#pin", "123456")
    if first:                             # a navigation that brings no document
        page.evaluate("s => document.querySelector(s).click()", first)
        page.wait_for_timeout(300)
    _press(page, page)
    _unread(rec.stop())
    assert bodies_read == []


def test_a_request_not_noted_as_it_was_sent_is_not_read(context, bodies_read, monkeypatch):
    monkeypatch.setattr(recorder, "_MOST_UNANSWERED", 0)
    page, rec = _start(context)
    _press(page, page, "#list")
    _unread(rec.stop())
    assert bodies_read == []


def test_no_request_is_held_once_it_is_answered_has_failed_or_the_recording_stopped(context):
    page, rec = _start(context)
    page.route("**/api/broken", lambda route: route.abort())
    page.evaluate("send('/api/broken').catch(() => 0)")
    page.evaluate("fetch('/docs').then(r => r.text())")
    page.wait_for_timeout(300)
    assert rec._sent == {}
    rec._sent[1] = [None, None]
    rec.stop()
    assert rec._sent == {}


def test_many_answers_in_a_row_are_all_still_described(context, bodies_read):
    page, rec = _start(context)
    page.evaluate("Promise.all(Array.from({length: 40}, () => send('/api/documents')))")
    page.wait_for_timeout(1000)
    report = rec.stop()
    assert len(report["requests"]) == 40 and "sign_in_request" not in report["dropped"]


def test_the_next_document_after_a_typed_password_is_read_again(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/quick")
    page.fill("#pin", CANARY)
    _press(page, page)
    page.goto(HOST + "/docs")
    _press(page, page, "#list")
    assert "post_keys" in rec.stop()["requests"][1] and len(bodies_read) == 1


def test_a_window_a_provider_keeps_and_never_draws_costs_nothing(context, bodies_read):
    page, rec = _start(context, "/kept", password_field=recorder.DRAWN_PASSWORD_FIELD)
    _press(page, page, "#list")
    assert "post_keys" in rec.stop()["requests"][0] and len(bodies_read) == 1


def test_a_page_that_cannot_be_checked_is_not_read(context, bodies_read, monkeypatch):
    page, rec = _start(context)

    def broken(url):
        raise RuntimeError("gone")
    monkeypatch.setattr(recorder, "sign_in_address", broken)
    _press(page, page, "#list")
    _unread(rec.stop())
    assert bodies_read == []


def test_the_apps_own_sign_in_check_is_not_asked_for_each_request(context, bodies_read):
    """Some wait for the page, and one reads all of it."""
    asked = []
    page, rec = _start(context, looks_signed_out=lambda p: asked.append(p) and False)
    _press(page, page, "#list")
    assert "post_keys" in rec.stop()["requests"][0] and len(asked) == 1


@pytest.mark.parametrize("url, is_one", [
    ("https://a.test/login", True), ("https://a.test/auth/sign-in", True),
    ("https://a.test/api/signIn", True), ("https://a.test/v1/accessToken", True),
    ("https://a.test/oauth2/v1/x", True), ("https://a.test/#/log-in?x=1", True),
    ("https://a.test/Anmeldung", True), ("https://a.test/%6Cogin", True),
    ("https://[broken", True),
    # A bank's signed-in pages may sit on a host called login.
    ("https://login.a.test/documents", False), ("https://a.test/documents?next=/login", False),
    ("https://a.test/blogin/statements", False), ("https://a.test/design/inbox", False),
    ("https://a.test/authors/documents", False), ("", False)])
def test_an_address_is_a_sign_ins_by_its_words(url, is_one):
    assert recorder.sign_in_address(url) is is_one
