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
  body: JSON.stringify(to === "/api/exchange"
    ? {username: "u", password: "%s"} : {year: 2031})}); }""" % CANARY
FORM = '<input id="pin" type="password">'

PAGES = {
    "/docs": "<button id=list onclick=\"send('/api/documents')\">Show</button>"
             "<a id=open href=/welcome target=_blank>Open</a>",
    # An address that says nothing, so only the password field does.
    "/welcome": FORM + "<button id=go onclick=\"send('/api/exchange')\">Go</button>",
    # The form goes away as the button is pressed, before the request is seen.
    "/quick": FORM + "<button id=go onclick=\"document.getElementById('pin').remove();"
              "send('/api/exchange')\">Go</button>",
    # A token fetched by the page that shows the form.
    "/asks": FORM + "<button id=go onclick=\"fetch('/api/exchange')\">Go</button>",
    # A code sent as its last digit arrives, from a field that then goes.
    "/code": "<input id=pin autocomplete=one-time-code><script>"
             "const f = document.getElementById('pin'); f.addEventListener('input', () => {"
             "if (f.value.length === 6) { f.remove(); send('/api/exchange'); } });</script>",
    "/codes": "<input id=pin name=otp><button id=go onclick=\""
              "document.getElementById('pin').remove();send('/api/exchange')\">Go</button>",
    "/file": FORM + "<button id=go onclick=\"document.getElementById('pin').remove();"
             "send('/api/exchange')\">Go</button><a id=file href=/nothing>File</a>",
    # A form that goes as a form does, filled in by the browser.
    "/login/form": "<form method=post action=/api/exchange><input type=hidden name=p value=%s>"
                   "<button id=go>Go</button></form>" % CANARY,
    "/pdf": "<form method=post action=/api/pdf><button id=go>Go</button></form>",
    "/section": "<input id=pin autocomplete='section-a One-Time-Code'>"
                "<button id=go onclick=\"fetch('/api/exchange')\">Go</button>",
    # A frame that is there from the start and asks for the password later.
    "/outer": "<iframe src=/inner></iframe>",
    "/inner": "<button id=ask onclick=\"document.body.insertAdjacentHTML('beforeend',"
              "'<input id=pin type=password>')\">Ask</button><button id=go onclick=\""
              "document.getElementById('pin').remove();send('/api/exchange')\">Go</button>",
    # A code whose field is told by its label alone, and a password the
    # browser fills in, sent from a form in an open shadow root.
    "/label": "<label>TAN eingeben <input id=pin type=text></label><button id=go onclick=\""
              "this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    "/shadow": "<my-form></my-form><script>const r = document.querySelector('my-form')"
               ".attachShadow({mode: 'open'}); r.innerHTML = '<input type=password value=x>"
               "<button id=go>Go</button>'; r.getElementById('go').onclick = () => {"
               "r.querySelector('input').remove(); send('/api/exchange'); };</script>",
    # Words beside the field that no label ties to it.
    "/beside": "<div><span>Bitte SMS-Code eingeben</span><input id=pin type=number></div>"
               "<button id=go onclick=\"this.previousSibling.remove();send('/api/exchange')\">"
               "Go</button>",
    "/boxes": "<div><p>Enter your verification code</p>" + "<input maxlength=1>" * 6 + "</div>"
              "<button id=go onclick=\"this.previousSibling.remove();send('/api/exchange')\">"
              "Go</button>",
    "/hcode": "<h1>Bitte geben Sie den Code ein</h1><input name=code><button id=go "
              "onclick=\"this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    "/scode": "<p>Enter the code we sent to your phone.</p><input type=text><button id=go "
              "onclick=\"this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    "/six": "<div><p>" + "<input maxlength=1>" * 6 + "</p></div><button id=go "
            "onclick=\"this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    "/keeps": "<iframe id=f src=/welcome style='visibility:hidden'></iframe>"
              "<button id=list onclick=\"send('/api/documents')\">Show</button>",
    "/headed": "<h1>Wir haben Ihnen eine TAN per SMS geschickt</h1><main><form><p><label>"
               "Bestätigungsnummer <input></label></p></form></main><button id=go onclick=\""
               "this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    "/french": "<label>Code de vérification <input type=tel name=answer></label><button id=go "
               "onclick=\"this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    "/wrapped": "<label>One-time\n   code for your credit card account <input name=challenge>"
                "</label><button id=go onclick=\"this.previousSibling.remove();"
                "send('/api/exchange')\">Go</button>",
    "/fully": "<label>One-time verification code for your credit card account <input></label>"
              "<button id=go onclick=\"this.previousSibling.remove();send('/api/exchange')\">"
              "Go</button>",
    "/unique": "<label>Code à usage unique <input></label><button id=go "
               "onclick=\"this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    "/access": "<label>One-time access code <input></label><button id=go "
               "onclick=\"this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    "/digits": "<input placeholder='Enter the one-time 6-digit verification code for your "
               "credit card account'><button id=go "
               "onclick=\"this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    "/titled": "<input name=answer title='One-time code'><button id=go "
               "onclick=\"this.previousSibling.remove();send('/api/exchange')\">Go</button>",
    # The button is outside the shadow root that holds the field.
    "/outside": "<my-form></my-form><button id=go onclick=\"document.querySelector('my-form')"
                ".remove();send('/api/exchange')\">Go</button><script>"
                "document.querySelector('my-form').attachShadow({mode: 'open'}).innerHTML = "
                "'<input type=password value=x>';</script>",
    # The page asks for a challenge as its frame shows the password field.
    "/parent": "<iframe src=/inner></iframe><button id=go onclick=\"frames[0].document"
               ".getElementById('ask').click();setTimeout(() => fetch('/api/exchange'), 0)\">"
               "Go</button>",
    "/accounts/signin/home": "<button id=list onclick=\"send('/api/documents')\">Show</button>",
    "/popup": FORM + "<button id=go onclick=\"opener.send('/api/exchange');window.close()\">"
              "Go</button>",
    "/framed": "<iframe src=/welcome></iframe>",
    # The first step of a sign-in, with no password field yet.
    "/login": "<button id=go onclick=\"send('/api/exchange')\">Next</button>",
    "/kept": "<div style=display:none>%s</div>"
             "<button id=list onclick=\"send('/api/documents')\">Show</button>" % FORM,
}


def _route(route):
    path = urlsplit(route.request.url).path
    if path == "/api/pdf":
        route.fulfill(status=200, content_type="application/pdf", body=b"%PDF-1.4\n%%EOF\n")
    elif path == "/nothing":
        # A download, so the document stays as it is.
        route.fulfill(status=200, content_type="application/octet-stream",
                      headers={"Content-Disposition": "attachment; filename=a.bin"}, body="a")
    elif path.startswith("/api/"):
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"documents": [{"id": CANARY}]}))
    else:
        route.fulfill(status=200, content_type="text/html",
                      body="<script>%s</script>%s" % (SEND, PAGES.get(path, "")))


class _Shared:
    """One Chromium for every test of this file, started by the first test
    that asks for it. Each test has a context of its own, which holds its
    own pages, cookies, storage and routes, so no test sees another's."""
    driver = browser = None

    def started(self):
        if self.browser is None:
            pw = pytest.importorskip("playwright.sync_api")
            try:
                self.driver = pw.sync_playwright().start()
                self.browser = self.driver.chromium.launch(headless=True)
            except Exception as e:
                self.stop()
                pytest.skip("no browser to drive: %s" % e)
        return self.browser

    def stop(self):
        browser, driver = self.browser, self.driver
        self.browser = self.driver = None
        try:
            if browser is not None:
                browser.close()
        finally:
            if driver is not None:
                driver.stop()


@pytest.fixture(scope="module")
def shared():
    got = _Shared()
    yield got
    got.stop()


@pytest.fixture()
def own_playwright(shared):
    """For a test that starts a Playwright of its own, since a thread holds
    one at a time. The next test that wants the shared one starts it again."""
    shared.stop()


@pytest.fixture()
def context(shared):
    ctx = shared.started().new_context()
    try:
        ctx.route("**/*", _route)
        yield ctx
    finally:
        ctx.close()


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
def decoded(monkeypatch):
    """Each time the recorder took a request body as text, or parsed text
    holding the canary. A body is scanned for its names as bytes."""
    pw = pytest.importorskip("playwright.sync_api")
    seen = []
    text = pw.Request.post_data
    monkeypatch.setattr(pw.Request, "post_data", property(
        lambda request: (seen.append("post_data"), text.fget(request))[1]))
    loads = json.loads

    def parse(raw, *args, **kw):
        # Only the recorder's own. Playwright parses its messages and what
        # came back, which carry the canary too.
        if sys._getframe(1).f_globals.get("__name__") == recorder.__name__ and CANARY.encode() in (
                raw if isinstance(raw, (bytes, bytearray)) else str(raw).encode()):
            seen.append("parsed")
        return loads(raw, *args, **kw)
    monkeypatch.setattr(json, "loads", parse)
    return seen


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


def test_a_form_that_is_answered_with_json_is_not_read(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/login/form")
    _press(page, page)
    _unread(rec.stop())
    assert bodies_read == []


def test_a_form_that_brings_a_pdf_is_no_sign_in(context, bodies_read):
    page, rec = _start(context, "/pdf")
    _press(page, page)
    report = rec.stop()
    assert [e["type"] for e in report["requests"]] == ["pdf"] and bodies_read == []
    assert "sign_in_request" not in report["dropped"]


def test_a_code_field_marked_with_more_than_one_word_is_seen(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/section")
    _press(page, page)
    _unread(rec.stop(), "GET")


def test_a_password_asked_for_in_a_frame_already_open_is_not_read(context, bodies_read):
    page, rec = _start(context, "/outer")
    frame = page.frames[1]
    frame.click("#ask")
    frame.fill("#pin", CANARY)
    _press(page, frame)
    _unread(rec.stop())
    assert bodies_read == []


def test_nothing_is_taken_up_once_the_recording_is_stopping(context):
    page, rec = _start(context)
    rec._stopping = True
    tab = context.new_page()
    assert tab not in rec._watched
    rec._stopping = False
    rec.stop()
    page.evaluate("send('/api/documents')")
    page.wait_for_timeout(200)
    assert rec.report()["requests"] == [] and rec._sent == {}


@pytest.mark.parametrize("path", ["/label", "/shadow", "/quick", "/beside", "/boxes", "/outside", "/hcode", "/scode", "/six", "/headed", "/french", "/wrapped", "/fully", "/unique", "/access", "/digits", "/titled"])
def test_a_field_nobody_entered_is_seen_before_it_goes(context, bodies_read, path):
    page, rec = _start(context)
    page.goto(HOST + path)
    page.evaluate("""() => { const at = document.querySelector('my-form');
      (document.querySelector('#go') || at.shadowRoot.querySelector('#go')).click(); }""")
    page.wait_for_timeout(500)
    _unread(rec.stop())
    assert bodies_read == []


def test_a_pin_code_field_keeps_the_sign_in_unread(context, bodies_read):
    page, rec = _start(context)
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend',
      '<input name="pin_code" aria-label="PIN code">')""")
    _press(page, page, "#list")
    _unread(rec.stop())
    assert bodies_read == []


def test_what_a_sign_in_tab_hands_to_its_opener_is_not_read(context, bodies_read):
    page, rec = _start(context)
    with page.expect_popup() as opened:
        page.evaluate("window.open('/popup')")
    opened.value.wait_for_selector("#go")
    with page.expect_response("**/api/**"):
        opened.value.evaluate("document.querySelector('#go').click()")
    page.wait_for_timeout(300)
    _unread(rec.stop())
    assert bodies_read == []


def test_a_code_in_an_address_is_not_described(context):
    page, rec = _start(context)
    page.evaluate("fetch('/api/token?code=%s')" % CANARY)
    page.wait_for_timeout(300)
    report = rec.stop()
    assert not {"query", "query_keys"} & set(report["requests"][0])


def test_a_page_about_one_time_payments_is_no_sign_in(context, bodies_read):
    page, rec = _start(context)
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend',
      '<label>One-time payment <input></label><input name=pincode><input placeholder=Search>'
      + '<input name=promo_code aria-label="Promotion code">')""")
    _press(page, page, "#list")
    report = rec.stop()
    assert "post_keys" in report["requests"][0] and not report["dropped"].get("sign_in_seen")


@pytest.mark.parametrize("markup", [
    '<label>Enter your postal PIN code <input></label>',
    '<input name=pincode>',
    '<label>Secret <input name=secret></label>',
    '<label>Pinned notes <input></label>',
    '<p>Select the accounts you want to pin</p><button>1</button><button>2</button>',
    '<p>Choose Change PIN to update your card PIN</p>',
    '<p>Choose your PIN delivery method</p><button>?</button><button>Continue</button>',
    '<p>Select your PIN reminder preference below.</p><button>Continue</button>',
    '<aside><div><p>Enter your PIN</p></div></aside>',
    '<input type=hidden name=otp_enabled>',
    '<input type=hidden name=pin_required>',
    '<input type=hidden name=has_password>',
    '<input type=hidden name=show_password>',
    '<input type=hidden name=current_password>',
    '<label>Answer to question 3 <input></label>',
    '<h2>Statements</h2><label>Account <select><option>All</option></select></label>'
    '<label>Year <select><option>All</option></select></label><input placeholder=Search>',
    '<p>What is your first name?</p>'
    '<label>Your answer to question 3 <input></label>',
])
def test_an_ordinary_page_keeps_its_click_and_request(context, bodies_read, markup):
    page, rec = _start(context)
    page.evaluate("markup => document.body.insertAdjacentHTML('beforeend', markup)", markup)
    _press(page, page, "#list")
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    (step,) = report["steps"]
    assert step["action"] == "click" and step["label"] == "Show"
    assert "post_keys" in report["requests"][0] and len(bodies_read) == 1


PAGE_BUTTONS = "<button>1</button><button>2</button><button>3</button>"
FOUR_BUTTONS = PAGE_BUTTONS + "<button>4</button>"


@pytest.mark.parametrize("markup", [
    "<footer>We will never ask you to enter your password or PIN by email.</footer>",
    "<p>Never enter your password on a site you don't trust.</p>",
    "<aside>You can type your password with the on-screen keyboard<button>Dismiss</button></aside>",
    "<p>Enter your PIN at any ATM to activate your card.</p>",
    "<p>Your PIN must be 4 digits.<button>Learn more</button></p>",
    "<p>Forgot your password? Provide your email...<button>Help</button></p>",
    "<h2>Password</h2><p>Last changed 2024.</p>" + PAGE_BUTTONS,
    "<h2>Manage card PIN</h2><p>You can change your PIN at any time.</p>" + PAGE_BUTTONS,
    "<p>Enter your PIN at any ATM.</p>" + PAGE_BUTTONS,
    "<h2>Password</h2><div>" + FOUR_BUTTONS + "<button>Next</button></div>",
    "<h2>Password</h2><div>" + FOUR_BUTTONS + "</div><button>Next</button>",
    "<h2>Password</h2><div><button>Previous</button>" + FOUR_BUTTONS + "</div>",
    "<h2>Password</h2><div>Page 1 of 4 " + FOUR_BUTTONS + "</div>",
    "<h2>Password</h2><nav>" + FOUR_BUTTONS + "</nav>",
    "<h2>Password</h2><div aria-label=Pagination>" + FOUR_BUTTONS + "</div>",
    "<aside><p>Enter your PIN</p></aside><div>" + FOUR_BUTTONS + "</div>",
    "<p>Enter characters from your password</p><label for=account>Account</label><h2>Statements</h2>",
    "<h2>Password</h2><div><button>?</button><button>+</button><button>-</button><button>1</button></div>",
], ids=["email-footer", "safety-advice", "keyboard-tip", "atm-instruction", "pin-length",
        "password-help", "password-history", "manage-pin", "atm-and-pages", "next",
        "next-beside-group", "previous", "page-label", "nav", "pagination", "separate-buttons",
        "separate-select", "symbol-buttons"])
def test_password_advice_and_page_numbers_keep_document_steps_readable(context, bodies_read, markup):
    page, rec = _start(context)
    page.evaluate("""markup => {
      document.body.innerHTML = markup + '<main><label>Account <select id=account><option>All</option>' +
        '<option>Other</option></select></label><button id=go>Download</button>' +
        '<button id=next>Next</button></main>';
      document.getElementById('go').onclick = () => send('/api/documents');
    }""", markup)
    page.select_option("select", index=1)
    _press(page, page)
    page.click("#next")
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    selected, download, later = report["steps"]
    assert selected["label"] == "Account" and selected["option"] == "Other"
    assert download["label"] == "Download" and later["label"] == "Next"
    assert report["requests"][0]["post_keys"] == ["year"] and len(bodies_read) == 1


@pytest.mark.parametrize("advice", [
    "<footer>We will never ask you to enter your password or PIN by email.</footer>",
    "<p>Enter your PIN at any ATM.</p>",
])
def test_numbered_page_buttons_keep_navigation_names_but_not_their_places(context, advice):
    """A page number is a single key, and a key's place among the others
    would tell which one it is on a pad of a fixed order (#399, round 10)."""
    page, rec = _start(context)
    page.evaluate("""markup => {
      document.body.innerHTML = markup;
      for (const button of document.querySelectorAll('button')) button.click();
    }""", advice + "<div><button>Previous</button>" + PAGE_BUTTONS + "<button>Next</button></div>")
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    assert [step["label"] for step in report["steps"]] == ["Previous", "", "", "", "Next"]
    shapes = [step["structure"] for step in report["steps"][1:4]]
    assert shapes[0] == shapes[1] == shapes[2]
    for step in report["steps"][1:4]:
        assert step["locator"] == {"how": "role", "role": "button"}
        (button,) = step["structure"]["root"]["children"][-1]["children"]
        assert button["target"]


@pytest.mark.parametrize("control", [
    '<button aria-label="Account" data-testid="key-A"><span>A</span></button>',
    '<a href="#" title="Account">8</a>',
    '<input type=button value="8" aria-label="Account">',
    '<button aria-label="Account"><span>9</span><small>WXYZ</small></button>',
    '<button>9<small data-testid="key-nine">WXYZ</small></button>',
    '<button aria-label="A">Account</button>',
    '<button aria-label="Account"><span hidden>Key</span>8</button>',
])
def test_a_single_key_is_unnamed_without_a_sign_in(context, control):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }", control)
    page.locator("small" if "<small" in control else "button, a, input").click()
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    (step,) = report["steps"]
    assert step["label"] == ""
    assert step["locator"] == {"how": "role", "role": "link" if "<a " in control else "button"}


@pytest.mark.parametrize("marker", ["data-testid", "id", "name", "aria-label"])
def test_an_unnamed_key_with_only_a_site_marker_still_records_a_step(context, marker):
    page, rec = _start(context)
    page.evaluate("""attr => {
      document.body.innerHTML = '<div>9</div>';
      document.querySelector('div').setAttribute(attr, 'key-nine');
    }""", marker)
    page.click("div")
    (step,) = rec.stop()["steps"]
    assert step["action"] == "click" and step["label"] == ""
    assert step["locator"] == {"how": "unresolved", "tag": "div"}


def test_the_page_shape_keeps_no_keys_position_and_never_reads_its_character(context):
    page, rec = _start(context)
    page.evaluate("""() => {
      document.body.innerHTML = '<button aria-label="Account">&nbsp;7&nbsp;<small>PQRS</small></button>';
      window.reads = 0;
      const key = document.querySelector('button');
      Object.defineProperty(key.firstChild, 'data', {get() { window.reads++; return '7'; }});
    }""")
    page.click("button")
    (step,) = rec.stop()["steps"]
    assert step["label"] == "" and step["locator"] == {"how": "role", "role": "button"}
    (key,) = step["structure"]["root"]["children"]
    assert key["target"]
    assert page.evaluate("window.reads") == 0


@pytest.mark.parametrize("label", ["Security", "Security type", "Character set",
                                   "Letter 2 of 5", "Characters 1-20", "Letters 2 to 5",
                                   "Choose your PIN delivery method",
                                   "Select your PIN reminder preference below."])
def test_an_ordinary_select_keeps_its_option_and_request(context, bodies_read, label):
    page, rec = _start(context)
    page.evaluate("""label => document.body.insertAdjacentHTML('beforeend', '<label>' + label +
      ' <select id=choice><option>All</option><option>Other</option></select></label>')""", label)
    page.select_option("#choice", index=1)
    _press(page, page, "#list")
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    selected, clicked = report["steps"]
    assert selected["action"] == "select" and selected["option"] == "Other"
    assert clicked["action"] == "click" and clicked["label"] == "Show"
    assert "post_keys" in report["requests"][0] and len(bodies_read) == 1


@pytest.mark.parametrize("field", [
    "<label>Booking confirmation code <input></label>",
    "<div>Trip lookup, enter the confirmation code from your flight <input></div>",
    "<label>Security code (CVV) <input></label>",
    "<label>Promo code <input name=code></label>",
    "<label>SWIFT code <input></label>",
    "<label>One-time use promo code <input></label>",
    "<label>Security code <input autocomplete='cc-csc'></label>",
    "<input name=product_code placeholder='Product code'>",
    "<label>One-time shipping note <input></label>",
    "<div>Booking confirmation code <input name=code></div>",
    "<p>TAN eingeben</p><div role=search><input></div>",
    "<div style=display:none><h2>Enter your one-time code</h2></div><input placeholder=Search>",
    "<div style=display:none><h2>Enter your one-time code</h2></div><p><input></p>",
    "<div>Enter your ZIP code <input></div>",
    "<iframe src=/welcome width=0 height=0 style='border:0'></iframe>",
    "<div><a>Change PIN</a> <input placeholder=Search></div>",
    "<input type=password style='width:0;height:0;border:0;padding:0'>"])
def test_a_field_that_is_no_sign_in_costs_nothing(context, bodies_read, field):
    page, rec = _start(context, password_field=recorder.DRAWN_PASSWORD_FIELD)
    page.evaluate("f => document.body.insertAdjacentHTML('beforeend', f)", field)
    page.wait_for_timeout(150)
    _press(page, page, "#list")
    report = rec.stop()
    assert "post_keys" in report["requests"][0] and not report["dropped"].get("sign_in_seen")


def test_a_challenge_asked_for_as_a_frame_shows_its_field_is_not_read(context, bodies_read):
    page, rec = _start(context, "/parent")
    _press(page, page)
    _unread(rec.stop(), "GET")
    assert bodies_read == []


def test_a_token_after_the_hash_is_not_described(context):
    page, rec = _start(context)
    page.click("#list")
    page.evaluate("location.hash = 'access_token=jan.bank.012345'")
    page.wait_for_timeout(300)
    landed = rec.stop()["steps"][-1]["effect"]["landed_on"]
    assert "#" not in landed and "bank" not in landed


def test_a_signed_in_page_kept_under_signin_is_read(context, bodies_read):
    page, rec = _start(context, "/accounts/signin/home", looks_signed_out=lambda p: False)
    _press(page, page, "#list")
    assert "post_keys" in rec.stop()["requests"][0]


def test_a_sign_in_the_page_goes_to_by_its_hash_is_not_read(context, bodies_read):
    page, rec = _start(context, "/accounts/signin/home", looks_signed_out=lambda p: False)
    page.evaluate("location.hash = '#/signon'")
    _press(page, page, "#list")
    _unread(rec.stop())
    assert bodies_read == []


def test_a_frame_counts_once_the_page_shows_it(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/keeps")
    page.wait_for_timeout(200)
    _press(page, page, "#list")
    page.evaluate("document.getElementById('f').style.visibility = 'visible'")
    _press(page, page.frames[1])
    first, second = rec.stop()["requests"]
    assert "post_keys" in first and second["shape"] == recorder.NOT_READ
    assert len(bodies_read) == 1


def test_a_frame_the_page_shows_is_seen_before_anyone_is_in_it(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/keeps")
    page.wait_for_timeout(200)
    page.evaluate("document.getElementById('f').style.visibility = 'visible'")
    page.wait_for_timeout(150)
    _press(page, page, "#list")
    _unread(rec.stop())


def test_only_the_whole_hosts_an_app_names_are_taken_from_it():
    from types import SimpleNamespace
    site = SimpleNamespace(LOGIN_URL_MARKERS=["/olb/", "/login.html", "//auth.bank.test/"],
                           SIGN_IN_HOSTS={"id.bank.test"})
    assert recorder._sign_in_hosts(site) == {"auth.bank.test", "id.bank.test"}


def test_a_host_the_app_names_for_signing_in_is_not_read(context, bodies_read):
    page, rec = _start(context, sign_in_hosts=("example.test",))
    _press(page, page, "#list")
    _unread(rec.stop())
    assert bodies_read == []


def test_a_frame_that_stops_answering_does_not_hold_up_stop(own_playwright):
    """One on another host has a process of its own, so only it is stuck."""
    import time
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(headless=True, args=["--site-per-process"])
        except Exception as e:
            pytest.skip("no browser to drive: %s" % e)
        page = browser.new_page()
        page.route("**/*", lambda r: r.fulfill(
            status=200, content_type="text/html",
            body="<script>setTimeout(() => { for (;;) {} }, 1500)</script>"
            if "other.example" in r.request.url else
            "<button id=b>Go</button><iframe src=https://other.example/></iframe>"))
        page.goto(HOST + "/docs")
        rec = recorder.Recorder(page, is_safe_url=lambda u: True)
        rec.start()
        page.click("#b")
        page.wait_for_timeout(2500)
        began = time.monotonic()
        assert rec.stop()["steps"] and time.monotonic() - began < 10
        browser.close()


def test_a_code_field_that_comes_and_goes_in_a_shadow_root_is_seen(context, bodies_read):
    page, rec = _start(context)
    page.evaluate("""() => { const at = document.createElement('my-code');
      document.body.append(at); at.attachShadow({mode: 'open'}); }""")
    page.wait_for_timeout(150)
    page.evaluate("""() => { const r = document.querySelector('my-code').shadowRoot;
      r.innerHTML = '<input autocomplete=one-time-code>';
      setTimeout(() => { r.innerHTML = ''; send('/api/exchange'); }, 150); }""")
    page.wait_for_timeout(600)
    _unread(rec.stop())
    assert bodies_read == []


@pytest.mark.parametrize("change", [
    "document.getElementById('step').setAttribute('aria-label', 'One-time code')",
    "document.getElementById('says').firstChild.data = 'One-time code'"])
def test_a_field_that_becomes_one_for_a_code_is_seen(context, bodies_read, change):
    page, rec = _start(context)
    page.evaluate("""() => { document.body.insertAdjacentHTML('beforeend',
      '<label for=step id=says>Email address</label><input id=step>');
      document.getElementById('step').focus(); }""")
    page.wait_for_timeout(150)
    assert not rec._sign_in_seen
    page.evaluate(change)
    page.wait_for_timeout(150)
    page.evaluate("document.getElementById('step').remove(); send('/api/exchange')")
    page.wait_for_timeout(300)
    _unread(rec.stop())
    assert bodies_read == []


def test_a_frame_that_stops_answering_midway_does_not_hold_up_the_start(own_playwright):
    import time
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(headless=True, args=["--site-per-process"])
        except Exception as e:
            pytest.skip("no browser to drive: %s" % e)
        page = browser.new_page()
        page.route("**/*", lambda r: r.fulfill(
            status=200, content_type="text/html", body="A page"
            if "other.example" in r.request.url else "<iframe src=https://other.example/></iframe>"))
        page.goto(HOST + "/docs")
        rec = recorder.Recorder(page, is_safe_url=lambda u: True)
        began = time.monotonic()
        rec._run_in(page.frames[1], "(name) => { for (;;) {} }")
        assert time.monotonic() - began < 8
        browser.close()


def test_a_path_the_app_calls_signed_in_is_read_when_reached_later(context, bodies_read):
    page, rec = _start(context, signed_in_paths=("/accounts/signin/",))
    page.click("#list")
    page.evaluate("location.href = '/accounts/signin/home?action=statements'")
    page.wait_for_selector("#list")
    page.wait_for_timeout(200)
    landed = rec.steps[-1]["effect"]["landed_on"]
    assert "?" in landed
    _press(page, page, "#list")
    assert "post_keys" in rec.stop()["requests"][-1]


def test_nothing_looks_for_a_field_once_the_recording_is_over(context):
    page, rec = _start(context)
    rec.stop()
    page.evaluate("""() => { window.walks = 0; const real = document.createTreeWalker;
      document.createTreeWalker = function () { window.walks++; return real.apply(this, arguments); };
      for (let i = 0; i < 5; i++) document.body.append(document.createElement('p')); }""")
    page.wait_for_timeout(200)
    assert page.evaluate("window.walks") == 0


@pytest.mark.parametrize("first_saw_sign_in", [False, True], ids=["ordinary", "after-sign-in"])
def test_a_later_recording_of_the_same_document_hears_it_again(
        own_playwright, tmp_path_factory, first_saw_sign_in):
    """As it is done, each one attached to the same open browser anew."""
    from paperpull_core import browser as browser_launcher, testkit
    pw = pytest.importorskip("playwright.sync_api")
    found = browser_launcher.browser_candidates(mode=browser_launcher.BUNDLED)
    if not found:
        pytest.skip("no browser to drive")
    try:
        with testkit.drawn_browser(found[0][1], lambda: tmp_path_factory.mktemp("profile"),
                                   only_tab=True) as url, pw.sync_playwright() as driver:
            for turn in range(2):
                browser = driver.chromium.connect_over_cdp(url)
                page = browser.contexts[0].pages[0]
                page.context.route("**/*", _route)
                if not turn:
                    page.goto(HOST + "/docs")
                rec = recorder.Recorder(page, provider="Testco", is_safe_url=lambda u: True)
                rec.start()
                page.click("#list")
                page.wait_for_timeout(300)
                if not turn and first_saw_sign_in:
                    page.goto(HOST + "/welcome")
                    page.wait_for_timeout(200)
                    page.goto(HOST + "/docs")
                if turn:
                    page.evaluate("document.body.insertAdjacentHTML('beforeend', '%s')" % FORM)
                    page.wait_for_timeout(200)
                report = rec.stop()
                assert [s["action"] for s in report["steps"]] == ["click"], turn
                assert report["steps"][0]["label"] == "Show"
                assert bool(report["dropped"].get("sign_in_seen")) is (bool(turn) or first_saw_sign_in)
                browser.close()
    except testkit.NoDebugPort:
        pytest.skip("the browser opened no debugging port")


def test_a_request_sent_before_the_recording_is_not_called_a_sign_in(context):
    page, rec = _start(context)
    with page.expect_response("**/api/**") as got:
        page.click("#list")
    page.wait_for_timeout(200)
    rec.requests.clear()
    for key in list(rec.dropped):
        rec.dropped.pop(key)
    rec._on_response(got.value)            # its start is forgotten by now
    report = rec.stop()
    assert report["requests"][0]["shape"] == recorder.NOT_NOTED
    assert report["dropped"] == {"unnoted_request": 1}


def test_a_start_that_fails_leaves_the_apps_own_watch_reading(context, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from paperpull_core import api_census
    page = context.new_page()
    page.goto(HOST + "/docs")

    def fails(self):
        raise RuntimeError("closed")
    monkeypatch.setattr(recorder.Recorder, "start", fails)
    with pytest.raises(RuntimeError):
        recorder.record_session(page, SimpleNamespace(is_safe_url=lambda u: True), tmp_path,
                                "Testco", say=lambda *a: None)
    assert api_census._paused is False


def test_the_apps_own_watch_reads_nothing_while_record_runs(context, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from paperpull_core import api_census
    page = context.new_page()
    page.goto(HOST + "/docs")
    seen = api_census.Requests(page)
    seen.start()

    def person(p, stop_file, say):
        _press(page, page, "#list")
    monkeypatch.setattr(recorder, "_wait_for_stop", person)
    recorder.record_session(page, SimpleNamespace(is_safe_url=lambda u: True), tmp_path,
                            "Testco", say=lambda *a: None)
    assert [e["shape"] for e in seen.report()["seen"]] == ["not read"]
    _press(page, page, "#list")
    assert isinstance(seen.report()["seen"][1]["shape"], dict)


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
def test_a_typed_secret_holds_past_a_navigation_that_brings_no_document(context, bodies_read, path, first):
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
    (entry,) = rec.stop()["requests"]
    assert entry["shape"] == recorder.NOT_NOTED and "post_keys" not in entry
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


def test_nothing_is_read_after_a_sign_in_and_the_recording_says_so(context, bodies_read):
    page, rec = _start(context)
    page.goto(HOST + "/quick")
    _press(page, page)
    page.goto(HOST + "/docs")
    _press(page, page, "#list")
    report = rec.stop()
    assert [e["shape"] for e in report["requests"]] == [recorder.NOT_READ] * 2
    assert report["dropped"]["sign_in_seen"] == 1 and bodies_read == []
    assert "Sign in first, then record again" in rec.summary()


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


@pytest.mark.parametrize("attr", ["contenteditable", "role=textbox", "role=searchbox",
                                  "role=combobox"])
def test_a_field_with_text_nodes_is_named_only_by_its_label(context, attr):
    page, rec = _start(context)
    page.evaluate("""attr => {
      document.body.innerHTML = '<div id=field ' + attr + '><span></span></div>';
      const text = document.querySelector('#field span').appendChild(document.createTextNode(''));
      text.data = 'Personal';
      window.reads = 0;
      Object.defineProperty(text, 'data', {get() { window.reads++; return 'Personal'; }});
    }""", attr)
    page.click("#field span")
    page.locator("#field").evaluate("el => el.setAttribute('aria-label', 'Search statements')")
    page.click("#field span")
    unnamed, named = rec.stop()["steps"]
    assert unnamed["label"] == "" and "name" not in unnamed["locator"]
    assert named["label"] == "Search statements"
    assert page.evaluate("window.reads") == 0


@pytest.mark.parametrize("test_id, locator", [
    ("", {"how": "role", "role": "form"}),
    ("data-testid=statements", {"how": "testid", "value": "statements"}),
])
def test_a_submit_never_uses_the_forms_words(context, test_id, locator):
    page, rec = _start(context)
    page.evaluate("""attr => {
      document.body.innerHTML = '<form id=statement ' + attr +
        '><div contenteditable>Personal</div></form>';
      const form = document.querySelector('form');
      window.reads = 0;
      const text = form.innerText;
      Object.defineProperty(form, 'innerText', {get() { window.reads++; return text; }});
      form.dispatchEvent(new Event('submit', {bubbles: true, cancelable: true}));
    }""", test_id)
    (step,) = rec.stop()["steps"]
    assert step["action"] == "submit" and step["locator"] == locator and step["label"] == ""
    assert page.evaluate("window.reads") == 0


@pytest.mark.parametrize("markup", [
    '<label><span>Statement</span><textarea id=field>Personal</textarea></label>',
    '<div id=words><span>Statement </span><button>Personal</button>'
    '<div contenteditable>Personal</div><div role=textbox>Personal</div></div>'
    '<input id=field aria-labelledby=words>',
])
def test_a_wrapping_label_only_reads_text_outside_controls(context, markup):
    page, rec = _start(context)
    page.evaluate("markup => { document.body.innerHTML = markup; }", markup)
    page.click("#field")
    (step,) = rec.stop()["steps"]
    assert step["label"] == "Statement" and step["locator"]["name"] == "Statement"


@pytest.mark.parametrize("navigate", [False, True], ids=["field-shown", "after-sign-in"])
def test_a_sign_in_keypad_click_keeps_no_name(context, navigate):
    page, rec = _start(context)
    page.goto(HOST + "/welcome")
    if navigate:
        page.focus("#pin")
        page.wait_for_timeout(150)
        assert rec._sign_in_seen
        page.goto(HOST + "/docs")
    page.evaluate("""() => {
      document.body.insertAdjacentHTML('beforeend', '<button id=key>7</button>');
      const key = document.querySelector('#key');
      window.reads = 0;
      Object.defineProperty(key, 'innerText', {get() { window.reads++; return '7'; }});
    }""")
    page.click("#key")
    report = rec.stop()
    assert report["dropped"]["sign_in_seen"] == 1
    (step,) = report["steps"]
    assert step["action"] == "click" and step["label"] == ""
    assert not {"name", "value"} & set(step["locator"])
    if not navigate:
        assert page.evaluate("window.reads") == 0


@pytest.mark.parametrize("markup", [
    '<input type=hidden name=pin>',
    '<input type=hidden name=pinBlock>',
    '<input type=hidden id=loginPasscode>',
    '<input type=hidden name=memorable>',
    '<input type=hidden id=secret>',
    '<input type=hidden name=password>',
    '<input type=hidden name=encryptedPassword>',
    '<input type=hidden id=j_password>',
    '<input type=hidden name=encryptedPasscode>',
    '<input type=hidden name=encrypted_pass_phrase>',
    'Select your passcode',
    '<p>Enter your <strong>PIN</strong></p>',
    *["<h2>%s</h2><button>3</button>" % prompt
      for prompt in ("Enter your PIN number", "Enter your passcode with the keypad",
                     "Enter your PIN and press OK", "Tap your passcode digits",
                     "Enter your PIN for card ending 1234", "Enter your 6-digit passcode")],
    '<h2>Card PIN</h2><button>Help</button><button>3</button>',
    '<h2>Choose characters from your memorable word</h2><div id=pad></div>',
    '<h2>Tap the letters of your memorable word</h2><div><div><button>A</button>'
    '<button>B</button></div><div id=pad></div></div>',
    '<h2>Please provide letters 2 and 5</h2>',
])
def test_a_keypad_needs_no_visible_input_to_hide_its_keys(context, bodies_read, markup):
    page, rec = _start(context)
    page.evaluate("""markup => {
      document.body.innerHTML = markup;
      const pad = document.getElementById('pad') || document.body;
      pad.insertAdjacentHTML('beforeend', '<button>1</button><button> 2 </button>' +
        '<button>4</button><button id=key>7</button>');
      const key = document.getElementById('key');
      window.reads = 0;
      Object.defineProperty(key, 'innerText', {get() { window.reads++; return '7'; }});
      Object.defineProperty(key.firstChild, 'data', {get() { window.reads++; return '7'; }});
    }""", markup)
    with page.expect_response("**/api/documents"):
        page.evaluate("send('/api/documents')")
    page.click("#key")
    report = rec.stop()
    _unread(report)
    assert bodies_read == []
    assert report["dropped"]["sign_in_seen"] == 1
    (step,) = report["steps"]
    assert step["action"] == "click" and step["label"] == ""
    assert step["locator"] == {"how": "unresolved"}
    assert page.evaluate("window.reads") == 0


KEY_CELLS = ["<button>%s</button>" % digit for digit in "123456789"]
LAST_ROW = ["<span></span>", "<button>0</button>", "<button>Del</button>"]
PAD = "<div>" + "".join(KEY_CELLS) + "</div>"
ROWS = [KEY_CELLS[i:i + 3] for i in (0, 3, 6)] + [LAST_ROW]
PROMPT = "<h3>Enter your PIN</h3>"


@pytest.mark.parametrize("layout", [
    PROMPT + "<div>" + "".join(KEY_CELLS + LAST_ROW) + "</div>",
    PROMPT + "<div>" + "".join("<div>%s</div>" % "".join(row) for row in ROWS) + "</div>",
    PROMPT + "<table>" + "".join("<tr>" + "".join("<td>%s</td>" % cell for cell in row)
                                 + "</tr>" for row in ROWS) + "</table>",
    "<div>" + PROMPT + "</div>" + PAD,
    PROMPT + "<div><div>" + PAD + "</div></div>",
    PROMPT + "<div>● ● ● ●</div>" + PAD,
    PROMPT + "<div role=alert></div>" + PAD,
    PROMPT + "<p>Use the keypad below.</p>" + PAD,
    "<div role=dialog><div><div><div>" + PROMPT + "</div></div></div><div><div>● ● ● ●</div>"
    + PAD + "<div><button>Clear</button><button>OK</button></div></div></div>",
    PAD + PROMPT,
    PROMPT + "<div>" + "".join("<button>%s<small>%s</small></button>" % (digit, letters)
                               for digit, letters in zip("23456789", (
                                   "ABC", "DEF", "GHI", "JKL", "MNO", "PQRS", "TUV", "WXYZ")))
    + "</div>",
    PROMPT + "<div>" + "".join("<input type=button value=%s>" % digit for digit in "1234567890")
    + "</div>",
    "<h3>Enter your PIN code</h3>" + PAD,
    PROMPT + "<div>" + "".join(KEY_CELLS) + "<button>0</button><button>Next</button></div>",
], ids=["grid-spacer", "row-spacer", "table", "wrapped-prompt", "nested-pad", "pin-dots",
        "empty-alert", "hint", "dialog", "pad-first", "phone-letters", "input-buttons",
        "pin-code", "pad-with-next"])
def test_keypad_layout_hides_the_keys_and_leaves_the_request_unread(context, bodies_read, layout):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }", layout)
    page.locator("button, input[type=button]").first.click()
    with page.expect_response("**/api/documents"):
        page.evaluate("send('/api/documents')")
    report = rec.stop()
    (step,) = report["steps"]
    assert step["action"] == "click" and step["label"] == ""
    assert step["locator"] == {"how": "unresolved"}
    assert report["dropped"]["sign_in_seen"] == 1
    _unread(report)
    assert bodies_read == []


@pytest.mark.parametrize("markup", [
    *["<label>%s <select></select></label>" % label
      for label in ("Character 2", "Memorable word", "Secret character", "PIN", "Passcode",
                    "Security question", "2nd letter", "Letter 2", "PIN digit 1",
                    "Character 2 of your memorable word", "Letter 2 - password")],
    "<select name=pin></select>",
    "<h2>Enter characters from your password</h2><label>Character 3 of 8 <select></select></label>",
    "<h2>Password</h2><label>Character 3 of 8 <select></select></label>",
])
def test_a_secret_select_never_reads_its_option(context, bodies_read, markup):
    page, rec = _start(context)
    page.evaluate("""markup => {
      document.body.insertAdjacentHTML('beforeend', markup);
      const choice = document.querySelector('select');
      choice.innerHTML = '<option>x</option><option>q</option>';
      const opt = choice.options[1];
      window.reads = 0;
      Object.defineProperty(opt, 'textContent', {get() { window.reads++; return 'q'; }});
    }""", markup)
    page.select_option("select", index=1)
    _press(page, page, "#list")
    report = rec.stop()
    _unread(report)
    assert bodies_read == []
    step, click = report["steps"]
    assert report["dropped"]["sign_in_seen"] == 1
    assert step["action"] == "select" and step["option"] == "" and step["label"] == ""
    assert step["locator"] == {"how": "unresolved"}
    assert click["action"] == "click" and click["label"] == "" and click["locator"] == {"how": "unresolved"}
    assert page.evaluate("window.reads") == 0


def test_a_memorable_word_prompt_protects_a_select_with_a_neutral_label(context, bodies_read):
    page, rec = _start(context)
    page.evaluate("""() => document.body.insertAdjacentHTML('beforeend',
      '<p>Please select the 2nd, 5th and 8th letters of your memorable word</p>' +
      '<label>Choose <select id=choice><option>x</option><option>q</option></select></label>')""")
    page.select_option("#choice", index=1)
    _press(page, page, "#list")
    report = rec.stop()
    _unread(report)
    assert bodies_read == []
    assert report["steps"][0]["action"] == "select" and report["steps"][0]["option"] == ""


@pytest.mark.parametrize("navigate", [False, True], ids=["same-page", "new-page"])
def test_a_select_and_check_after_a_sign_in_are_unnamed(context, navigate):
    page, rec = _start(context)
    page.goto(HOST + "/welcome")
    page.focus("#pin")
    page.wait_for_timeout(150)
    assert rec._sign_in_seen
    if navigate:
        page.goto(HOST + "/docs")
    page.evaluate("""() => {
      document.body.innerHTML = '<label>Month <select id=month><option>April</option>' +
        '<option>May</option></select></label><label>Confirm <input type=checkbox id=ok></label>';
      window.reads = 0;
      const option = document.getElementById('month').options[1];
      Object.defineProperty(option, 'textContent', {get() { window.reads++; return 'May'; }});
      const check = document.getElementById('ok');
      Object.defineProperty(check, 'checked', {get() { window.reads++; return true; }});
    }""")
    page.select_option("#month", index=1)
    page.dispatch_event("#ok", "change", {"bubbles": True})
    selected, checked = rec.stop()["steps"]
    assert selected["action"] == "select" and selected["option"] == ""
    assert checked["action"] == "check" and "checked" not in checked
    for step in (selected, checked):
        assert step["label"] == "" and step["locator"] == {"how": "unresolved"}
    if not navigate:
        assert page.evaluate("window.reads") == 0


@pytest.mark.parametrize("label", ["Answer to your security question", "Security question",
                                   "Question for your security", "Answer to the secret question",
                                   "Your memorable response", "PW", "PWD", "Passphrase", "Credential"])
def test_the_fields_own_words_protect_a_post_to_a_neutral_address(context, bodies_read, label):
    page, rec = _start(context)
    page.evaluate("""([label, word]) => {
      document.body.innerHTML = '<label>' + label + ' <input name=a1></label>' +
                                '<button id=go>Go</button>';
      const field = document.querySelector('input');
      field.value = word;
      document.getElementById('go').onclick = () => fetch('/api/data', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({user: 'u', a1: field.value})
      });
    }""", [label, CANARY])
    _press(page, page)
    report = rec.stop()
    _unread(report)
    assert report["dropped"]["sign_in_seen"] == 1 and bodies_read == []


@pytest.mark.parametrize("question", ["What was the name of your first pet?",
                                      "What is your mother's maiden name?",
                                      "In what city were you born?"])
def test_an_answer_field_beside_a_security_question_protects_the_request(
        context, bodies_read, question):
    page, rec = _start(context)
    page.evaluate("""([question, word]) => {
      document.body.innerHTML = '<p>' + question + '</p><label>Your answer <input id=answer></label>' +
                                '<button id=go>Go</button>';
      const field = document.getElementById('answer');
      field.value = word;
      document.getElementById('go').onclick = () => fetch('/api/data', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({answer: field.value})
      });
    }""", [question, CANARY])
    _press(page, page)
    report = rec.stop()
    _unread(report)
    assert report["dropped"]["sign_in_seen"] == 1 and bodies_read == []


@pytest.mark.parametrize("markup", [
    '<style>.masked {-webkit-text-security:disc}</style><input class=masked>',
    '<label>Memorable word <input></label>',
    '<label>Security question answer <input></label>',
    '<input name=accountPIN>',
    '<input aria-label="Pass code">',
    '<input name=accountSecret>',
])
def test_a_secret_field_protects_a_post_to_a_generic_address(context, bodies_read, markup):
    page, rec = _start(context)
    page.evaluate("""markup => {
      document.body.innerHTML = markup + '<button id=go>Go</button>';
      document.getElementById('go').onclick = () => send('/api/submit');
    }""", markup)
    _press(page, page)
    report = rec.stop()
    _unread(report)
    assert report["dropped"]["sign_in_seen"] == 1 and bodies_read == []


@pytest.mark.parametrize("markup, key", [
    ('<label>PIN <input name=pin></label>', 'pin'),
    ('<label>Card PIN <input></label>', 'cardPin'),
    ('<label>Your PIN <input name=userPin></label>', 'customerPin'),
    ('<label>Transaction PIN <input type=tel name=tpin></label>', 'tpin'),
    ('<input name=tpin>', 'tpin'),
    ('<input name=mpin>', 'mpin'),
    ('<input name=otp placeholder=OTP>', 'otp'),
    ('<label>OTP <input name=otp></label>', 'otp'),
    ('<input name=otpcode>', 'otp'),
    ('<p>Use your 4-digit PIN.</p><input id=pin type=number>', 'pin'),
])
def test_a_pin_or_otp_field_hides_its_request_and_click(context, bodies_read, markup, key):
    page, rec = _start(context)
    page.evaluate("""([markup, key]) => {
      document.body.innerHTML = markup + '<button id=go>Go</button>';
      const field = document.querySelector('input');
      field.value = '7319';
      document.getElementById('go').onclick = () => fetch('/api/data', {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({[key]: field.value})
      });
    }""", [markup, key])
    _press(page, page)
    report = rec.stop()
    _unread(report)
    assert report["dropped"]["sign_in_seen"] == 1 and bodies_read == []
    (step,) = report["steps"]
    assert step["action"] == "click" and step["label"] == ""
    assert step["locator"] == {"how": "unresolved"}


def test_a_post_from_a_closed_shadow_root_is_checked_by_its_keys(context, monkeypatch, decoded):
    pw = pytest.importorskip("playwright.sync_api")
    reads = []
    real = pw.Response.json
    monkeypatch.setattr(pw.Response, "json", lambda response: (reads.append(True), real(response))[1])
    page, rec = _start(context)
    page.evaluate("""word => {
      const host = document.body.appendChild(document.createElement('div'));
      const root = host.attachShadow({mode: 'closed'});
      root.innerHTML = '<input type=password><button>Go</button>';
      const field = root.querySelector('input');
      field.value = word;
      root.querySelector('button').onclick = () => fetch('/api/submit?ref=' + word, {
        method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({variables: {credentials: {password: field.value}}})
      });
      window.press = () => root.querySelector('button').click();
    }""", CANARY)
    with page.expect_response("**/api/submit?*"):
        page.evaluate("press()")
    page.wait_for_timeout(300)
    _unread(rec.stop())
    assert reads == [] and decoded == []


@pytest.mark.parametrize("url, is_one", [
    *[("https://a.test/api/" + word, True)
      for word in ("auth", "identity", "consent", "session", "verify", "challenge", "reauth")],
    ("https://a.test/login", True), ("https://a.test/auth/sign-in", True),
    ("https://a.test/api/signIn", True), ("https://a.test/v1/accessToken", True),
    ("https://a.test/oauth2/v1/x", True), ("https://a.test/#/log-in?x=1", True),
    ("https://a.test/Anmeldung", True), ("https://a.test/%6Cogin", True),
    ("https://[broken", True),
    # A bank's signed-in pages may sit on a host called login.
    ("https://a.test/sso/exchange", True), ("https://a.test/api/edocs-sso/members", False),
    ("https://login.a.test/documents", False), ("https://a.test/documents?next=/login", False),
    ("https://a.test/blogin/statements", False), ("https://a.test/design/inbox", False),
    ("https://a.test/authors/documents", False),
    ("https://a.test/api/preauth/sessionless", False), ("", False)])
def test_an_address_is_a_sign_ins_by_its_words(url, is_one):
    assert recorder.sign_in_address(url) is is_one


def test_a_redirect_of_a_sign_in_is_not_read(own_playwright, bodies_read):
    """Against a server on this machine, since a made-up answer may not be a
    redirect. A 307 has the browser send the same body again."""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    pw = pytest.importorskip("playwright.sync_api")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self._say(200, "text/html", "<script>%s</script>" % SEND)

        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            to = {"/oauth/token": "/api/exchange", "/api/old": "/api/new"}.get(self.path)
            if to:
                self._say(307, "text/plain", "", to)
            else:
                self._say(200, "application/json", '{"documents": []}')

        def _say(self, status, kind, body, to=""):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            if to:
                self.send_header("Location", to)
            self.end_headers()
            self.wfile.write(body.encode())
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    here = "http://127.0.0.1:%d" % server.server_port
    driver = browser = None
    try:
        try:
            driver = pw.sync_playwright().start()
            browser = driver.chromium.launch(headless=True)
        except Exception as e:
            pytest.skip("no browser to drive: %s" % e)
        page = browser.new_page()
        page.goto(here + "/docs")
        rec = recorder.Recorder(page, is_safe_url=lambda u: (u or "").startswith(here))
        rec.start()
        for path in ("/oauth/token", "/api/old"):
            page.evaluate("to => send(to).then(r => r.text())", path)
            page.wait_for_timeout(300)
        left, read = rec.stop()["requests"]
        assert left["shape"] == recorder.NOT_READ and "post_keys" not in left
        assert "post_keys" in read and len(bodies_read) == 1
    finally:
        if browser:
            browser.close()
        if driver:
            driver.stop()
        server.shutdown()
        server.server_close()


# -- What makes a key, and what does not (#399, round 9) ----------------------
# A key is one letter or digit in any script, on its face, in its name or in
# its picture. A symbol is not a key when the control is named in words, and
# a face with more words after it is a name, not a key.

SR_ONLY = ("<style>.sr{position:absolute;width:1px;height:1px;overflow:hidden;"
           "clip:rect(0 0 0 0)}</style>")
PICTURE = "src='data:,' width=12 height=12"
KEY_STYLES = {
    "image-alt": lambda c: "<button class=k><img alt='%s' %s></button>" % (c, PICTURE),
    "aria-digit": lambda c: "<button class=k aria-label='%s'><svg width=12 height=12></svg></button>" % c,
    "aria-word": lambda c: ("<button class=k aria-label='Digit %s'><svg width=12 height=12>"
                            "</svg></button>" % c),
    "svg-label": lambda c: ("<button class=k><svg role=img aria-label='%s' width=12 height=12>"
                            "</svg></button>" % c),
    "title-only": lambda c: "<button class=k title='%s'><img alt='' %s></button>" % (c, PICTURE),
    "hidden-word": lambda c: "<button class=k><span class=sr>Digit </span>%s</button>" % c,
    "fullwidth": lambda c: "<button class=k>%s</button>" % chr(0xff10 + int(c)),
    "arabic-indic": lambda c: "<button class=k>%s</button>" % chr(0x660 + int(c)),
    "zero-width": lambda c: "<button class=k>\u200b%s\u200b</button>" % c,
    "cyrillic": lambda c: "<button class=k>%s</button>" % "ЖБДЦФЛПШЮЯ"[int(c)],
    "unnamed-picture": lambda c: ("<div role=button tabindex=0 class=k><img alt='' %s></div>"
                                  % PICTURE),
    "hidden-after": lambda c: "<button class=k>%s<span class=sr>digit</span></button>" % c,
    "spelled": lambda c: "<button class=k>%s</button>" % (
        "Zero One Two Three Four Five Six Seven Eight Nine".split(" ")[int(c)]),
    "labelled-by": lambda c: ("<span id=l%s class=sr>%s</span><button class=k "
                              "aria-labelledby=l%s></button>" % (c, c, c)),
    "submit-input": lambda c: "<input type=submit class=k value='%s'>" % c,
    "phone-caption": lambda c: "<button class=k>%s<small>%s</small></button>" % (
        c, "+ ABC DEF GHI JKL MNO PQRS TUV WXYZ".split(" ")[int(c) % 9]),
}


def _pad(style):
    return SR_ONLY + "<div>" + "".join(KEY_STYLES[style](c) for c in "7291345680") + "</div>"


@pytest.mark.parametrize("style", list(KEY_STYLES))
def test_a_key_of_any_kind_is_unnamed_without_a_prompt(context, style):
    page, rec = _start(context)
    page.evaluate("""html => {
      document.body.innerHTML = html;
      window.reads = 0;
      const key = document.querySelector('.k');
      const walk = document.createTreeWalker(key, NodeFilter.SHOW_TEXT);
      while (walk.nextNode()) {
        const node = walk.currentNode, text = node.data;
        Object.defineProperty(node, 'data', {get() { window.reads++; return text; }});
      }
    }""", _pad(style))
    page.locator(".k").first.click()
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    (step,) = report["steps"]
    assert step["action"] == "click" and step["label"] == ""
    assert "name" not in step["locator"] and "value" not in step["locator"]
    assert page.evaluate("window.reads") == 0


@pytest.mark.parametrize("style", list(KEY_STYLES))
def test_a_pad_of_any_kind_beside_its_prompt_leaves_the_request_unread(context, bodies_read, style):
    page, rec = _start(context)
    page.evaluate("""html => {
      document.body.innerHTML = html;
      document.getElementById('go').onclick = () => send('/api/exchange');
    }""", "<h2>Enter your PIN</h2>" + _pad(style) + "<button id=go>OK</button>")
    for key in page.locator(".k").all()[:4]:
        key.click()
    _press(page, page)
    report = rec.stop()
    _unread(report)
    assert bodies_read == [] and report["dropped"]["sign_in_seen"] == 1
    assert {step["label"] for step in report["steps"]} == {""}


@pytest.mark.parametrize("control, label", [
    ("<button id=t aria-label='Next page'>\u203a</button>", "Next page"),
    ("<a id=t href='#n' aria-label='Next'>\u00bb</a>", "Next"),
    ("<button id=t aria-label='Download statement'>\u2b07</button>", "Download statement"),
    ("<a id=t href='#d' title='Download'>\u2193</a>", "Download"),
    ("<a id=t href='#d' aria-label='Download PDF'><i>\ue900</i></a>", "Download PDF"),
    ("<a id=t href='#s'><span>\ue900</span> January statement</a>", "\ue900 January statement"),
    ("<a id=t href='#s'><span class=badge>3</span> Documents</a>", "3 Documents"),
    ("<button id=t><u>D</u>ownload</button>", "Download"),
    ("<div role=dialog><button id=t aria-label='Close'>\u00d7</button></div>", "Close"),
    ("<button id=t aria-label='Show more statements'>+</button>", "Show more statements"),
    ("<button id=t aria-label='More actions'>\u22ee</button>", "More actions"),
    ("<button id=t aria-label='Help'>?</button>", "Help"),
    ("<button id=t aria-label='Account'>?</button>", "Account"),
    ("<a id=t href='#s'>Statement 3</a>", "Statement 3"),
    ("<button id=t>Page 2 of 4</button>", "Page 2 of 4"),
    ("<input id=t type=submit value=Download>", "Download"),
    ("<a id=t href='#d' title='Download statement'>3 PDF</a>", "Download statement"),
    ("<button id=t name=page value=2>Next</button>", "Next"),
    ("<span id=c>3</span> <span id=k>Documents</span><a id=t href='#d' aria-labelledby='c k'>open</a>",
     "3 Documents"),
], ids=["next-arrow", "next-raquo", "download-glyph", "download-title", "download-icon-font",
        "icon-and-words", "badge", "access-key", "close", "show-more", "more-actions", "help",
        "symbol-with-word-label", "word-and-number", "page-of", "submit-input", "count-of-files",
        "button-sending-a-page", "named-by-two-elements"])
def test_an_ordinary_control_keeps_its_name(context, bodies_read, control, label):
    page, rec = _start(context)
    page.evaluate("""html => {
      document.body.innerHTML = html + '<button id=go>Show</button>';
      document.getElementById('go').onclick = () => send('/api/documents');
    }""", control)
    page.click("#t")
    _press(page, page)
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    clicked, shown = report["steps"]
    assert clicked["label"] and clicked["locator"].get("name") == clicked["label"]
    assert len(clicked["label"]) == len(label)
    assert shown["label"] == "Show"
    assert report["requests"][0]["post_keys"] == ["year"] and len(bodies_read) == 1


def test_a_button_with_an_aria_hidden_count_keeps_its_accessible_name(context):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }",
                  '<button aria-label="Statements"><span aria-hidden="true">3</span></button>')
    page.click("button")
    (step,) = rec.stop()["steps"]
    assert step["label"] == "Statements"
    assert step["locator"] == {"how": "role", "role": "button", "name": "Statements"}


CALENDAR = "<div><div>December 2026</div><div>" + "".join(
    "<button>%d</button>" % day for day in range(1, 32)) + "</div></div>"
INDEX = "<div>" + "".join("<button>%s</button>" % c for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ") + "</div>"


@pytest.mark.parametrize("markup", [
    "<div><p>Forgot your PIN? Enter your card number and we will help.</p></div>" + INDEX,
    "<p>Having trouble with your password? Enter your email address.</p>" + INDEX,
    "<section><p>Enter your PIN at any ATM to activate your card.</p><div><label>From</label>"
    + CALENDAR + "</div></section>",
    "<div><p>Enter your PIN at any ATM.</p></div><div><h3>Statement date</h3>" + CALENDAR + "</div>",
    "<h2>Card PIN</h2><div>" + "".join("<button aria-label='%s'>\u203a</button>" % name for name in (
        "Next page", "Show more", "Download statement", "More actions", "Close")) + "</div>",
    "<h2>Card PIN</h2><div>" + "".join(
        "<span id=n%d hidden>%s</span><button aria-labelledby=n%d><svg width=12 height=12></svg>"
        "</button>" % (i, name, i) for i, name in enumerate((
            "Next page", "Show more", "Download statement", "More actions", "Close"))) + "</div>",
], ids=["forgot-pin-index", "trouble-index", "calendar-card", "calendar-beside", "symbol-buttons",
        "pictures-named-elsewhere"])
def test_help_text_beside_letters_or_dates_is_no_keypad(context, bodies_read, markup):
    page, rec = _start(context)
    page.evaluate("""html => {
      document.body.innerHTML = '<main>' + html + '<button id=go>Download</button></main>';
      document.getElementById('go').onclick = () => send('/api/documents');
    }""", markup)
    _press(page, page)
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    assert [step["label"] for step in report["steps"]] == ["Download"]
    assert report["requests"][0]["post_keys"] == ["year"] and len(bodies_read) == 1



# -- Round 10 (#399) --------------------------------------------------------------
# A body is told by its names and no value in it is decoded. The look for a
# sign-in reads no live region and no words that name no credential. A key is
# never found by its own letter, its place or a choice made with it.

@pytest.mark.parametrize("body, kind", [
    ({"query": CANARY, "page": 2}, "application/json"),
    ([{"operationName": "Search", "variables": {"term": CANARY}}], "application/json"),
    ({"query": CANARY, "page": 2}, "text/plain;charset=UTF-8"),
], ids=["object", "batch", "json-as-text"])
def test_a_typed_search_in_a_request_body_is_never_decoded(context, decoded, body, kind):
    page, rec = _start(context)
    with page.expect_response("**/api/search"):
        page.evaluate("""([body, kind]) => fetch('/api/search', {method: 'POST',
          headers: {'content-type': kind}, body: JSON.stringify(body)})""", [body, kind])
    page.wait_for_timeout(300)
    report = rec.stop()
    (entry,) = report["requests"]
    if isinstance(body, dict):
        assert entry["post_keys"] == ["page", "query"]
    else:
        assert entry["post_items"] == [{"keys": ["operationName", "variables"], "operation": "Search"}]
    assert entry["shape"] != recorder.NOT_READ and decoded == []
    assert CANARY.lower() not in json.dumps(report).lower()


@pytest.mark.parametrize("body", ["password=" + CANARY, CANARY, '{"query": "%s"' % CANARY])
def test_a_body_whose_names_cannot_be_told_is_not_read(context, decoded, body):
    page, rec = _start(context)
    with page.expect_response("**/api/search"):
        page.evaluate("""body => fetch('/api/search', {method: 'POST',
          headers: {'content-type': 'text/plain'}, body})""", body)
    page.wait_for_timeout(300)
    report = rec.stop()
    (entry,) = report["requests"]
    assert entry["shape"] == recorder.NOT_CHECKED and report["dropped"]["unchecked_request"] == 1
    assert not {"post_keys", "post_items", "operation"} & set(entry)
    assert "sign_in_seen" not in report["dropped"] and decoded == []


@pytest.mark.parametrize("echo", [
    "<div role=status id=st></div>", "<output id=st></output>",
    "<div aria-live=polite id=st></div>", "<p id=st></p>",
], ids=["status", "output", "live", "plain"])
def test_the_look_for_a_sign_in_never_reads_what_a_search_echoes(context, echo):
    """A page that repeats a search, "Results for ...", repeats what was
    typed. A live region is never read, nor are words naming no credential."""
    page, rec = _start(context)
    page.evaluate("""echo => {
      document.body.innerHTML = '<div><input id=q>' + echo + '</div><button id=b>Go</button>';
      window.reads = 0;
      const q = document.getElementById('q'), st = document.getElementById('st');
      const live = st.localName !== 'p';
      q.addEventListener('input', () => {
        st.textContent = (live ? 'Enter your PIN, results for ' : 'Results for ') + q.value;
        const node = st.firstChild, text = node.data;
        for (const name of ['data', 'nodeValue', 'textContent'])
          Object.defineProperty(node, name, {get() { window.reads++; return text; }});
        for (const name of ['innerText', 'textContent', 'outerHTML', 'innerHTML'])
          Object.defineProperty(st, name, {get() { window.reads++; return text; }});
      });
    }""", echo)
    page.fill("#q", CANARY)
    page.wait_for_timeout(200)
    page.click("#b")
    page.wait_for_timeout(200)
    rec.stop()
    assert page.evaluate("window.reads") == 0


def _alone_on_its_way(structure):
    """Every level holds only the way down to the key, and a count of the rest."""
    node = structure["root"]
    while not node.get("target"):
        (node,) = node["children"]
    return node


PICTURE_KEY = "<button %s='%s'><img alt='' src='data:,' width=12 height=12></button>"


@pytest.mark.parametrize("marker", ["id", "name", "data-testid"])
@pytest.mark.parametrize("letters", [list("ABCDEFGHQZ"), ["key-" + c for c in "ABCDEFGHQZ"],
                                     ["btn" + c for c in "ABCDEFGHQZ"]], ids=["letter", "key-dash", "btn"])
def test_a_picture_key_is_never_found_by_its_own_letter(context, marker, letters):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }",
                  "<div>" + "".join(PICTURE_KEY % (marker, c) for c in letters) + "</div>")
    page.locator("[%s='%s']" % (marker, letters[8])).click()
    (step,) = rec.stop()["steps"]
    assert step["label"] == "" and step["locator"] == {"how": "role", "role": "button"}
    _alone_on_its_way(step["structure"])


def test_a_lone_picture_button_keeps_its_id(context):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }",
                  "<button id=menu-toggle><img alt='' src='data:,' width=12 height=12></button>")
    page.click("#menu-toggle")
    (step,) = rec.stop()["steps"]
    assert step["locator"]["how"] == "id"


def test_a_marker_of_one_character_never_leaves_the_recorder():
    """Whatever the page sends, since any script on it can call the binding."""
    page = type("P", (), {})()
    rec = recorder.Recorder.__new__(recorder.Recorder)
    rec.words = frozenset()
    for how in ("id", "name", "testid"):
        assert rec._clean_locator({"how": how, "value": " Q ", "role": "button"}) == {
            "how": "role", "role": "button"}
        assert rec._clean_locator({"how": how, "value": "Q"}) == {"how": "unresolved"}


@pytest.mark.parametrize("radio", [
    "<input type=radio name=letter aria-label='%s'>",
    "<label><input type=radio name=letter>%s</label>",
    "<input type=radio name=letter title='Letter %s'>",
], ids=["aria-label", "wrapping-label", "title"])
def test_a_letter_picker_of_radios_keeps_no_letter(context, radio):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }",
                  "<div>" + "".join(radio % c for c in "ABCDEFGHQZ") + "</div>")
    page.locator("input").nth(8).click()
    report = rec.stop()
    (step,) = report["steps"]
    assert step["action"] == "check" and step["label"] == "" and step["checked"] is True
    assert step["locator"] == {"how": "role", "role": "radio"}
    _alone_on_its_way(step["structure"])


LETTERS = "".join("<option>%s</option>" % c for c in "-abq")


@pytest.mark.parametrize("markup", [
    *[prompt + "<select aria-label=First>%s</select>" % LETTERS
      for prompt in ("<h2>Enter your password</h2>", "<p>Choose your passcode</p>",
                     "<h2>Enter your secret word</h2>", "<h2>Please enter your PIN</h2>")],
    "<h2>Enter characters 2 and 5 of your password</h2><div><span><select>%s</select></span>"
    "<span><select>%s</select></span></div>" % (LETTERS, LETTERS),
], ids=["password", "passcode", "secret-word", "pin", "characters-in-a-wrapper"])
def test_a_dropdown_beside_a_credential_prompt_keeps_no_option(context, bodies_read, markup):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }", markup)
    page.select_option("select >> nth=0", "q")
    with page.expect_response("**/api/documents"):
        page.evaluate("send('/api/documents')")
    page.wait_for_timeout(300)
    report = rec.stop()
    (step,) = report["steps"]
    assert step["action"] == "select" and step["option"] == "" and step["label"] == ""
    assert report["dropped"]["sign_in_seen"] == 1 and bodies_read == []
    _unread(report)


@pytest.mark.parametrize("markup", [
    "<p>Enter your PIN at any ATM to activate.</p><label>Statement year <select>%s</select></label>",
    "<h2>Enter your password</h2><select aria-label='Statement year'>%s</select>",
], ids=["advice-then-label", "named-for-what-it-picks"])
def test_a_dropdown_named_for_what_it_picks_keeps_its_option_after_pin_words(
        context, bodies_read, markup):
    page, rec = _start(context)
    page.evaluate("html => { document.body.insertAdjacentHTML('beforeend', html); }",
                  markup % "<option>All</option><option>Other</option>")
    page.select_option("select", "Other")
    _press(page, page, "#list")
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    selected, clicked = report["steps"]
    assert selected["option"] == "Other" and selected["label"] == "Statement year"
    assert "post_keys" in report["requests"][0] and len(bodies_read) == 1


def test_a_long_row_of_buttons_beside_a_prompt_is_not_walked(context):
    page, rec = _start(context)
    page.evaluate("""() => {
      document.body.innerHTML = '<h2>Enter your PIN</h2>' + '<button>Show more</button>'.repeat(20000);
    }""")
    page.wait_for_timeout(300)
    asked = page.evaluate("""() => {
      let asked = 0;
      const real = Element.prototype.getBoundingClientRect;
      Element.prototype.getBoundingClientRect = function () { asked++; return real.call(this); };
      window.__ppRecorderLook();
      Element.prototype.getBoundingClientRect = real;
      return asked;
    }""")
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    assert asked < 2000


# -- Round 11 (#399) --------------------------------------------------------------
# A dropdown named for its place, a pad of forms or of links, a pad named by
# its own label, a radio named by its value, a telephone pad's last row, a
# revealed password, a key in an address, a search in one, a later document,
# a folded multipart header and a tab nobody recorded.

def test_a_dropdown_named_first_keeps_no_option_whatever_its_id(context, bodies_read):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }",
                  "<h2>Enter your password</h2><select aria-label=First id=choice>%s</select>" % LETTERS)
    page.select_option("select", "q")
    with page.expect_response("**/api/documents"):
        page.evaluate("send('/api/documents')")
    page.wait_for_timeout(300)
    report = rec.stop()
    (step,) = report["steps"]
    assert step["option"] == "" and report["dropped"]["sign_in_seen"] == 1 and bodies_read == []


def test_a_pad_of_one_form_for_each_key_keeps_no_place_in_its_submit(context):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }", "<h2>Enter your PIN</h2><div>" + "".join(
        "<form onsubmit='event.preventDefault()'><button>%s</button></form>" % c for c in "1234567890") + "</div>")
    page.click("text=5")
    page.wait_for_timeout(300)
    report = rec.stop()
    assert [step["action"] for step in report["steps"]] == ["click", "submit"]
    for step in report["steps"]:
        assert step["label"] == "" and "structure" not in step
        assert step["locator"] == {"how": "unresolved"}


def test_a_key_alone_on_the_last_row_of_a_telephone_pad_keeps_no_count(context):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }", "<div>" + "".join(
        "<div>%s</div>" % "".join("<button>%s</button>" % c for c in row)
        for row in ("123", "456", "789", "0")) + "</div>")
    page.click("text=0")
    (step,) = rec.stop()["steps"]
    assert step["label"] == ""
    node = step["structure"]["root"]
    while not node.get("target"):
        assert "child_count" not in node and "more" not in node
        (node,) = node["children"]


@pytest.mark.parametrize("radio", [
    "<span><input type=radio name=l value=%s><span>%s</span></span>",
    "<span><input type=radio name=l value=%s></span>",
    "<span><span>%s</span><input type=radio name=l></span>",
], ids=["value-and-beside", "value", "beside"])
def test_a_radio_nothing_names_keeps_no_letter_of_its_value_or_beside_it(context, radio):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }",
                  "<div>" + "".join(radio.replace("%s", c) for c in "ABCDEFGHQZ") + "</div>")
    page.locator("input").nth(8).click()
    (step,) = rec.stop()["steps"]
    assert step["action"] == "check" and step["label"] == ""
    assert step["locator"] == {"how": "role", "role": "radio"}
    _alone_on_its_way(step["structure"])


def test_a_radio_named_yes_keeps_its_name(context):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }",
                  "<label><input type=radio name=a value=Y>Yes</label><label><input type=radio "
                  "name=a value=N>No</label>")
    page.click("input[value=Y]")
    (step,) = rec.stop()["steps"]
    assert step["label"] == "Yes"


def test_a_label_never_reads_a_live_region_wrapped_with_its_field(context):
    page, rec = _start(context)
    page.evaluate("""() => {
      document.body.innerHTML = '<label>Search <input id=q><span role=status id=st></span></label>' +
        '<button id=b>Go</button>';
      const q = document.getElementById('q');
      q.addEventListener('input', () => { document.getElementById('st').textContent = q.value; });
    }""")
    page.fill("#q", "January")
    page.click("#b")
    page.wait_for_timeout(200)
    fill, _ = rec.stop()["steps"]
    assert fill["action"] == "fill" and fill["label"] == "Search"


def test_a_code_prompt_in_a_live_region_protects_a_request_to_a_neutral_address(context, monkeypatch):
    pw = pytest.importorskip("playwright.sync_api")
    page, rec = _start(context)
    page.evaluate("""() => {
      document.body.innerHTML = '<p role="alert">Enter the code we sent</p>' +
        '<input id=challenge><button id=go>Continue</button>';
      const prompt = document.querySelector('[role="alert"]'), node = prompt.firstChild;
      const words = node.data;
      window.promptReads = 0;
      for (const name of ['innerText', 'textContent'])
        Object.defineProperty(prompt, name, {get() { window.promptReads++; return words; }});
      Object.defineProperty(node, 'data', {get() { window.promptReads++; return words; }});
      document.getElementById('go').onclick = () =>
        fetch('/api/continue?reference=' + document.getElementById('challenge').value);
    }""")
    reads = []
    original = pw.Response.json

    def read(response):
        reads.append(True)
        return original(response)

    monkeypatch.setattr(pw.Response, "json", read)
    page.fill("#challenge", "January")
    _press(page, page)
    report = rec.stop()
    _unread(report, method="GET")
    assert "january" not in json.dumps(report).lower()
    assert reads == []
    assert page.evaluate("window.promptReads") == 0


def test_a_label_inside_a_panel_the_page_announces_keeps_its_words(context):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }",
                  "<div aria-live=polite><label>Statement year <select><option>All</option>"
                  "<option>Other</option></select></label></div>")
    page.select_option("select", "Other")
    (step,) = rec.stop()["steps"]
    assert step["label"] == "Statement year" and step["option"] == "Other"


def test_a_line_that_repeats_boarding_pass_beside_its_field_is_never_read(context):
    page, rec = _start(context)
    page.evaluate("""() => {
      document.body.innerHTML = '<div><input id=q><p id=st></p></div><button id=b>Go</button>';
      window.reads = 0;
      const q = document.getElementById('q'), st = document.getElementById('st');
      q.addEventListener('input', () => {
        st.textContent = 'Results for ' + q.value;
        const node = st.firstChild, text = node.data;
        for (const name of ['data', 'nodeValue', 'textContent', 'wholeText'])
          Object.defineProperty(node, name, {get() { window.reads++; return text; }});
        for (const name of ['innerText', 'textContent'])
          Object.defineProperty(st, name, {get() { window.reads++; return text; }});
      });
    }""")
    page.fill("#q", "boarding pass")
    page.wait_for_timeout(200)
    page.click("#b")
    page.wait_for_timeout(200)
    rec.stop()
    assert page.evaluate("window.reads") == 0


@pytest.mark.parametrize("body", [
    {"form": {"operationName": "Download"}, "year": 1},
    {"operationName": "Download", "year": 1},
    [{"operationName": "Download", "year": 1}],
], ids=["nested", "outer", "batch-item"])
def test_a_forms_own_operation_name_is_never_decoded(context, monkeypatch, body):
    seen = []
    loads = json.loads
    monkeypatch.setattr(json, "loads", lambda raw, *a, **k: (
        sys._getframe(1).f_globals.get("__name__") == recorder.__name__ and b"Download" in (
            raw if isinstance(raw, (bytes, bytearray)) else str(raw).encode()) and seen.append(raw),
        loads(raw, *a, **k))[1])
    page, rec = _start(context)
    with page.expect_response("**/api/form"):
        page.evaluate("""body => fetch('/api/form', {method: 'POST',
          headers: {'content-type': 'application/json'}, body: JSON.stringify(body)})""", body)
    page.wait_for_timeout(300)
    (entry,) = rec.stop()["requests"]
    assert "operation" not in entry and '"operation":' not in json.dumps(entry.get("post_items"))
    assert seen == []


def test_a_graphql_call_still_names_its_operation(context):
    page, rec = _start(context)
    with page.expect_response("**/api/graphql"):
        page.evaluate("""() => fetch('/api/graphql', {method: 'POST',
          headers: {'content-type': 'application/json'},
          body: JSON.stringify({operationName: 'Statements', query: 'query Statements { a }'})})""")
    page.wait_for_timeout(300)
    (entry,) = rec.stop()["requests"]
    assert entry["operation"] == "Statements"


def test_a_key_named_in_an_address_never_leaves(context):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }", "<div>" + "".join(
        "<button onclick=\"fetch('/api/key/%s?d=%s')\">%s</button>" % (w, w, c) for c, w in zip(
            "1234567890", "one two three four five six seven eight nine zero".split())) + "</div>")
    with page.expect_response("**/api/**"):
        page.click("text=7")
    page.wait_for_timeout(300)
    report = rec.stop()
    (entry,) = report["requests"]
    assert entry["url"].endswith("/api/key/aaaaa") and "query" not in entry
    assert "seven" not in json.dumps(report)


def test_a_key_named_in_a_request_body_never_leaves(context):
    page, rec = _start(context)
    page.evaluate("""html => { document.body.innerHTML = html; window.press = (name) =>
      fetch('/api/press', {method: 'POST', headers: {'content-type': 'application/json'},
                           body: JSON.stringify({[name]: true})}); }""", "<div>" + "".join(
        "<button onclick=\"press('%s')\">%s</button>" % (w, c) for c, w in zip(
            "1234567890", "one two three four five six seven eight nine zero".split())) + "</div>")
    with page.expect_response("**/api/press"):
        page.click("text=7")
    page.wait_for_timeout(300)
    report = rec.stop()
    (entry,) = report["requests"]
    assert entry["post_keys"] == ["aaaaa"] and "seven" not in json.dumps(report)


def test_a_search_in_an_address_leaves_as_its_shape(context):
    page, rec = _start(context)
    with page.expect_response("**/api/search**"):
        page.evaluate("fetch('/api/search?query=January&docType=STATEMENT&searchText=Tax')")
    page.wait_for_timeout(300)
    (entry,) = rec.stop()["requests"]
    assert entry["query"] == "query=aaaaaaa&docType=STATEMENT&searchText=aaa"


@pytest.mark.parametrize("markup", [
    "<h2>Enter your PIN</h2><div>" + "".join("<a href='#'>%s</a> " % c for c in "1234567890") + "</div>",
    "<div role=group aria-label='Enter your PIN'>" + "".join(
        "<button>%s</button>" % c for c in "1234567890") + "</div>",
    "<input type=text autocomplete=current-password name=field1>",
], ids=["links", "named-group", "revealed-password"])
def test_a_pad_of_links_a_named_pad_or_a_revealed_password_leaves_the_request_unread(
        context, bodies_read, markup):
    page, rec = _start(context)
    page.evaluate("html => { document.body.innerHTML = html; }", markup)
    page.wait_for_timeout(200)
    with page.expect_response("**/api/documents"):
        page.evaluate("send('/api/documents')")
    page.wait_for_timeout(300)
    report = rec.stop()
    assert report["dropped"]["sign_in_seen"] == 1 and bodies_read == []
    _unread(report)


def test_a_document_after_a_sign_in_never_sends_an_option(context):
    PAGES["/after"] = "<select aria-label=Choice>%s</select>" % LETTERS
    page, rec = _start(context)
    page.evaluate("document.body.insertAdjacentHTML('beforeend', '<input type=password>')")
    sent = []
    real = rec._record_event
    rec._record_event = lambda record, *a, **k: (sent.append(record), real(record, *a, **k))[1]
    page.wait_for_timeout(200)
    page.goto(HOST + "/after")
    page.wait_for_timeout(300)
    page.select_option("select", "q")
    page.wait_for_timeout(300)
    report = rec.stop()
    assert report["dropped"]["sign_in_seen"] == 1
    assert [record.get("option") for record in sent] == [None]
    assert [step["option"] for step in report["steps"]] == [""]


@pytest.mark.parametrize("head", [
    'Content-Disposition: form-data;\r\n name="password"',
    "Content-Disposition: form-data; name*=utf-8''password",
], ids=["folded", "encoded-name"])
def test_a_multipart_password_with_an_unusual_header_is_not_read(context, decoded, head):
    page, rec = _start(context)
    body = "--bb\r\n%s\r\n\r\n%s\r\n--bb--\r\n" % (head, CANARY)
    with page.expect_response("**/api/upload"):
        page.evaluate("""body => fetch('/api/upload', {method: 'POST',
          headers: {'content-type': 'multipart/form-data; boundary=bb'}, body})""", body)
    page.wait_for_timeout(300)
    report = rec.stop()
    (entry,) = report["requests"]
    assert entry["shape"] in (recorder.NOT_READ, recorder.NOT_CHECKED)
    assert CANARY.lower() not in json.dumps(report).lower() and decoded == []


def test_an_off_site_tab_opened_by_a_tab_nobody_recorded_is_not_recorded(context):
    other = context.new_page()
    other.goto(HOST + "/docs")
    page, rec = _start(context)
    with context.expect_page() as opened:
        other.evaluate("window.open('https://elsewhere.test/docs')")
    popup = opened.value
    popup.wait_for_load_state()
    popup.click("#list")
    popup.wait_for_timeout(300)
    report = rec.stop()
    assert report["steps"] == [] and report["requests"] == []


def test_a_name_that_only_mentions_a_password_leaves_only_its_own_request_unread(context, bodies_read):
    page, rec = _start(context)
    with page.expect_response("**/api/preferences"):
        page.evaluate("""() => fetch('/api/preferences', {method: 'POST',
          headers: {'content-type': 'application/json'},
          body: JSON.stringify({showPasswordHelp: false})})""")
    page.wait_for_timeout(300)
    _press(page, page, "#list")
    report = rec.stop()
    assert "sign_in_seen" not in report["dropped"]
    saved, listed = report["requests"]
    assert saved["shape"] == recorder.NOT_READ and "post_keys" not in saved
    assert listed["post_keys"] == ["year"] and report["steps"][0]["label"] == "Show"
