"""PayPal's own error page is not a sign-in page or a security check (#284).

A tester's German personal account opened the statements address and the
tab showed PayPal's page that says it cannot be loaded for now. Login said
it was connected, Discover stopped with "did not hand over the statements
list", and no run wrote a file about it. Now the page is told apart from a
sign-in page and a check, the run stops once and says to open the monthly
statements by hand and try again, names the address as a shape only, and
writes a failure file of counts and shapes. Diagnose marks it and still
writes both of its files.

Every page here is invented and served by the browser's own router, which
aborts every other request, as in test_a_business_account. The one sentence
of PayPal's that is used is the short one the tester quoted.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import storage  # noqa: F401  binds this provider's AppSpec
import paypal_docs
import paypal_site as site
import business_pages as B

APP_DIR = Path(__file__).resolve().parents[1]
STATEMENTS = site.STATEMENTS_PAGE

ARGS = ["--disable-extensions", "--disable-sync", "--no-first-run",
        "--disable-background-networking", "--disable-component-update",
        "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND"]

GERMAN = ("Die Seite kann vorübergehend nicht geladen werden. Dies kann entweder an "
          "vorübergehenden Problemen mit unseren Servern liegen oder Sie wurden vom "
          "Internet getrennt.")


def _page(body, path=None, title="PayPal"):
    move = ("<script>history.replaceState(null, '', %s)</script>" % json.dumps(path)
            if path else "")
    return ("<!doctype html><html><head><meta charset='utf-8'><title>%s</title>%s</head>"
            "<body>%s</body></html>" % (title, move, body))


PAGES = {
    "german": _page("<main><h1>%s</h1><button>Neu laden</button></main>" % GERMAN),
    "english": _page("<main><h1>Sorry, this page is temporarily unavailable.</h1>"
                     "<button>Reload</button></main>"),
    # The same page somewhere else on PayPal, with a part that is not one of
    # PayPal's plain words and a query that could carry a token.
    "german_elsewhere": _page("<main><p>%s</p></main>" % GERMAN,
                              path="/de/webapps/Q7Z3K9/error?token=Q1W2E3R4"),
    "statements": _page("<main><h1>Statements</h1></main>", title="Statements"),
    # A working statements page that carries a notice with a marker in it.
    "notice": _page("<main><h1>Statements</h1><p>Some features are temporarily "
                    "unavailable.</p></main>", title="Statements"),
    "somewhere_else": _page("<main><h1>Help Center</h1></main>", path="/smarthelp/home"),
    "sign_in": _page("<form><input type='email'><input type='password'></form>",
                     path="/signin?returnUri=%2Fmyaccount%2Fstatements%2Fmonthly"),
}


def _month(key, name):
    return {"month": name, "date": key, "title": name,
            "monthNumber": int(key[4:6]), "year": key[:4]}


LIST = {"data": {"statements": [
    {"year": "2031", "details": [_month("20310201", "February"), _month("20310101", "January")]},
]}}


class FakePayPal:
    def __init__(self, context):
        self.lands = "german"
        self.list_status = 503
        self.loads = 0
        self.list_asked = 0
        self.pdf_status = 503
        self.pdf_asked = 0
        # Month keys whose statement does not come even when the rest do.
        self.pdf_fails = set()
        # A list fetch that fails outright, as a network error would.
        self.list_aborts = False
        # The list answered in HTML, as a 403 did for the tester (#284).
        self.list_html = False
        self.reports_loads = 0
        self.routed, self.requested = [], []
        context.on("request", lambda r: self.requested.append(r.url))
        context.route("**/*", self._answer)

    def _answer(self, route):
        url = route.request.url
        self.routed.append(url)
        if url == STATEMENTS:
            self.loads += 1
            route.fulfill(status=200, content_type="text/html; charset=utf-8",
                          body=PAGES[self.lands].encode("utf-8"))
        elif url == site.LIST_API and self.list_aborts:
            self.list_asked += 1
            route.abort()
        elif url == site.LIST_API and self.list_html:
            self.list_asked += 1
            route.fulfill(status=self.list_status, content_type="text/html",
                          body="<html><body>invented</body></html>")
        elif url == site.LIST_API:
            self.list_asked += 1
            route.fulfill(status=self.list_status, content_type="application/json",
                          body=json.dumps(LIST if self.list_status == 200 else {}))
        elif url.startswith(site.BASE + site.DOWNLOAD_PATH + "?"):
            self.pdf_asked += 1
            if self.pdf_status == 200 and not any(k in url for k in self.pdf_fails):
                route.fulfill(status=200, content_type="application/pdf",
                              body=b"%PDF-1.4 invented statement\n%%EOF\n")
            else:
                route.fulfill(status=503, content_type="text/html",
                              body="<html><body>invented</body></html>")
        else:
            if url.startswith(site.REPORTS_PAGE):
                self.reports_loads += 1
            route.abort()

    def nothing_got_past_the_router(self):
        return sorted(set(self.requested)) == sorted(set(self.routed))


@pytest.fixture(scope="module")
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    try:
        driver = pw.sync_playwright().start()
    except Exception as e:
        pytest.skip("no Playwright to drive: %s" % e)
    try:
        chromium = driver.chromium.launch(headless=True, args=ARGS)
    except Exception as e:
        driver.stop()
        pytest.skip("no bundled Chromium to drive: %s" % e)
    yield chromium
    chromium.close()
    driver.stop()


@pytest.fixture()
def paypal(browser, monkeypatch):
    B.statements_page_settles_at_once(monkeypatch)
    context = browser.new_context()
    fake = FakePayPal(context)
    page = context.new_page()
    yield fake, context, page
    context.close()


def _config(tmp_path):
    cfg = json.loads((APP_DIR / "config.example.json").read_text(encoding="utf-8"))
    cfg.update({"owner": "Tester", "output_dir": str(tmp_path / "out"),
                "delay_min_seconds": 0, "delay_max_seconds": 0})
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return path


def _attach(monkeypatch, context):
    def browser(self):
        self._context, self._cdp_mode = context, True
        return context
    monkeypatch.setattr(paypal_docs.App, "browser", browser)
    # Nobody at a console, as under the panel.
    monkeypatch.setattr(paypal_docs.browser_launcher, "ask_or_none", lambda prompt: None)


def _app(tmp_path, monkeypatch, context, *flags):
    _attach(monkeypatch, context)
    argv = list(flags) + ["--config", str(_config(tmp_path))]
    return paypal_docs.App(paypal_docs.build_parser().parse_args(argv))


def _said(capsys):
    return " ".join(capsys.readouterr().out.split())


def _files(tmp_path, stem):
    return sorted((tmp_path / "out").rglob("%s-*.json" % stem))


def _unavailable():
    return getattr(site, "PageUnavailable", None)


# -- the site layer ----------------------------------------------------------

@pytest.mark.parametrize("lands", ["german", "english"])
def test_paypals_error_page_is_its_own_page_not_a_sign_in_or_a_check(paypal, lands):
    fake, _, page = paypal
    fake.lands = lands
    with pytest.raises(Exception) as got:
        site.collect_download_docs(page)
    assert _unavailable() is not None and isinstance(got.value, _unavailable()), \
        "PayPal's error page was read as %s (%s)" % (type(got.value).__name__, got.value)
    assert got.value.where == "/myaccount/statements/monthly"
    assert site.detect_security_challenge(page) is None
    assert not site.looks_signed_out(page)
    assert site.landed_elsewhere(page) == ""
    assert fake.loads == 1 and fake.list_asked <= 1
    assert fake.nothing_got_past_the_router()


def test_the_error_page_elsewhere_on_paypal_is_named_as_a_shape_only(paypal):
    fake, _, page = paypal
    fake.lands = "german_elsewhere"
    with pytest.raises(Exception) as got:
        site.collect_download_docs(page)
    assert _unavailable() is not None and isinstance(got.value, _unavailable())
    assert got.value.where == "/.../webapps/.../..."
    for secret in ("Q7Z3K9", "Q1W2E3R4", "token", "/de/"):
        assert secret not in str(got.value)
    assert fake.loads == 1


def test_a_statements_page_whose_list_comes_is_still_read(paypal):
    fake, _, page = paypal
    fake.lands, fake.list_status = "statements", 200
    docs = site.collect_download_docs(page)
    assert len(docs) == 2
    assert site.error_page(page) == ""


def test_a_sign_in_page_is_still_a_sign_in_page(paypal):
    fake, _, page = paypal
    fake.lands = "sign_in"
    with pytest.raises(site.SessionExpired, match="sign-in page"):
        site.collect_download_docs(page)
    assert site.error_page(page) == ""


# -- the run -----------------------------------------------------------------

def test_login_on_the_error_page_does_not_say_success_and_writes_a_file(paypal, tmp_path,
                                                                       monkeypatch, capsys):
    fake, context, _ = paypal
    app = _app(tmp_path, monkeypatch, context, "--login")
    app.cmd_login()
    said = _said(capsys)
    assert "Success" not in said
    assert "PayPal's statements page did not load" in said
    assert "not a sign-in page or a security check" in said
    assert "Statements & Taxes" in said and "by hand" in said
    assert "nothing from your account is repeated" in said
    assert "rate limiting" not in said.lower()
    assert len(_files(tmp_path, "failure")) == 1
    assert fake.loads == 1
    assert fake.list_asked == 1, "the list decides, asked once"


def test_a_pilot_on_the_error_page_stops_once_with_a_failure_file(paypal, tmp_path,
                                                                   monkeypatch, capsys):
    fake, context, _ = paypal
    _attach(monkeypatch, context)
    with pytest.raises(SystemExit) as stopped:
        paypal_docs.main(["--pilot", "--config", str(_config(tmp_path))])
    assert stopped.value.code == 0
    out = capsys.readouterr().out
    said = " ".join(out.split())
    assert "PayPal's statements page did not load" in said
    assert "did not hand over the statements list" not in said
    assert "signed you out" not in said and "NOT attempt to bypass" not in said
    assert fake.loads == 1, "the statements address was loaded %d times" % fake.loads
    failures = _files(tmp_path, "failure")
    assert len(failures) == 1
    report = json.loads(failures[0].read_text(encoding="utf-8"))
    assert report["kind"] == "paperpull-failure" and "page" in report
    text = failures[0].read_text(encoding="utf-8")
    for word in ("vorübergehend", "Servern", "temporarily"):
        assert word not in text, "page text %r came out" % word
    result = [json.loads(line.split(" ", 1)[1]) for line in out.splitlines()
              if line.startswith("PAPERPULL_RUN_RESULT ")]
    assert result and result[-1]["stopped"] == 1
    assert fake.nothing_got_past_the_router()


def test_diagnose_on_the_error_page_writes_both_files_and_marks_it(paypal, tmp_path,
                                                                    monkeypatch, capsys):
    fake, context, _ = paypal
    _attach(monkeypatch, context)
    paypal_docs.main(["--diagnose", "--config", str(_config(tmp_path))])
    detailed = sorted((tmp_path / "out").rglob("diagnose-documents.json"))
    assert len(detailed) == 1
    info = json.loads(detailed[0].read_text(encoding="utf-8"))
    assert info.get("error_page") is True
    assert len(_files(tmp_path, "survey")) == 1


def test_a_list_refused_on_a_signed_in_page_writes_a_failure_file(paypal, tmp_path,
                                                                    monkeypatch, capsys):
    """The stop that said nothing to the Diagnostics folder."""
    fake, context, _ = paypal
    fake.lands, fake.list_status = "statements", 403
    app = _app(tmp_path, monkeypatch, context, "--discover")
    app.stats["mode"] = "discover"
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert "did not hand over the statements list" in _said(capsys)
    assert len(_files(tmp_path, "failure")) == 1
    assert fake.loads == 1


def test_a_download_that_finds_the_error_page_stops_the_run(paypal, tmp_path,
                                                             monkeypatch, capsys):
    """A Resume reads no list, so a statement's own download is where it
    meets the page. It stops once rather than fail every statement."""
    fake, context, page = paypal
    page.goto(STATEMENTS)
    app = _app(tmp_path, monkeypatch, context, "--resume")
    monkeypatch.setattr(app, "_already_done", lambda d: False)
    docs = [paypal_docs.Document(title="Monthly Statement - %s 2031" % m, category="Statement",
                                 date=d, summary="Monthly Statement",
                                 href=site.download_href(k))
            for m, d, k in (("February", "2031-02-28", "20310201"),
                            ("January", "2031-01-31", "20310101"))]
    with pytest.raises(SystemExit) as stopped:
        app.process(docs)
    assert stopped.value.code == 0
    said = _said(capsys)
    assert "PayPal's statements page did not load" in said
    assert said.count("[2/2]") == 0
    assert len(_files(tmp_path, "failure")) == 1
    # The statement did not come, so the list was asked once, and it did
    # not come either.
    assert fake.list_asked == 1 and fake.pdf_asked == 1


# -- from the review of this change ------------------------------------------
# A page that carries the words but whose list or statement still comes is
# read as it always was. Only a list or a statement that did not come is put
# down to PayPal's error page.

def _statements(*keys):
    names = {"02": "February", "01": "January", "12": "December"}
    return [paypal_docs.Document(title="Monthly Statement - %s %s" % (names[k[4:6]], k[:4]),
                                 category="Statement",
                                 date=site.month_end(int(k[:4]), int(k[4:6])),
                                 summary="Monthly Statement", href=site.download_href(k))
            for k in keys]


@pytest.mark.parametrize("lands", ["german", "notice"])
def test_the_words_with_a_list_that_comes_are_read_at_discover(paypal, tmp_path,
                                                                monkeypatch, capsys, lands):
    fake, context, _ = paypal
    fake.lands, fake.list_status = lands, 200
    app = _app(tmp_path, monkeypatch, context, "--discover")
    app.stats["mode"] = "discover"
    app.cmd_discover(quiet=True)
    assert len(app.discovery.data) == 2
    assert "did not load" not in _said(capsys)
    assert _files(tmp_path, "failure") == []


@pytest.mark.parametrize("lands", ["german", "notice"])
def test_the_words_with_a_list_that_comes_are_a_success_at_login(paypal, tmp_path,
                                                                  monkeypatch, capsys, lands):
    """Only the list proves a session, and here the list came."""
    fake, context, _ = paypal
    fake.lands, fake.list_status = lands, 200
    app = _app(tmp_path, monkeypatch, context, "--login")
    app.cmd_login()
    said = _said(capsys)
    assert "Success" in said and "did not load" not in said
    assert fake.list_asked == 1
    assert _files(tmp_path, "failure") == []


@pytest.mark.parametrize("lands", ["german", "notice"])
def test_a_statement_that_still_comes_is_taken_on_a_page_with_the_words(paypal, tmp_path,
                                                                         monkeypatch, capsys,
                                                                         lands):
    fake, context, page = paypal
    fake.lands, fake.pdf_status = lands, 200
    page.goto(STATEMENTS)
    app = _app(tmp_path, monkeypatch, context, "--resume")
    monkeypatch.setattr(app, "_already_done", lambda d: False)
    app.process(_statements("20310201", "20310101"))
    said = _said(capsys)
    assert "did not load" not in said
    assert fake.pdf_asked == 2
    assert "[2/2]" in said


def test_discover_on_another_paypal_page_writes_a_failure_file(paypal, tmp_path,
                                                               monkeypatch, capsys):
    fake, context, _ = paypal
    fake.lands = "somewhere_else"
    app = _app(tmp_path, monkeypatch, context, "--discover")
    app.stats["mode"] = "discover"
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert "instead of the statements page" in _said(capsys)
    assert len(_files(tmp_path, "failure-discover")) == 1


def test_logins_failure_file_is_named_for_login(paypal, tmp_path, monkeypatch, capsys):
    fake, context, _ = paypal
    app = _app(tmp_path, monkeypatch, context, "--login")
    app.cmd_login()
    assert len(_files(tmp_path, "failure-login")) == 1
    assert len(_files(tmp_path, "failure")) == 1


# -- from the second review of this change -----------------------------------
# A statement that did not come is put down to PayPal's error page only when
# the list, asked once, does not come either. A record this app cannot ask
# for, a sign-in answer, a 401 or a 403 is never that page's doing.

def _process(app, docs):
    try:
        app.process(docs)
    except SystemExit as e:
        return e.code
    return None


def test_one_statement_that_does_not_come_on_a_notice_page_is_failed_and_the_run_goes_on(
        paypal, tmp_path, monkeypatch, capsys):
    fake, context, page = paypal
    fake.lands, fake.list_status, fake.pdf_status = "notice", 200, 200
    fake.pdf_fails = {"20310101"}
    page.goto(STATEMENTS)
    app = _app(tmp_path, monkeypatch, context, "--resume")
    monkeypatch.setattr(app, "_already_done", lambda d: False)
    feb, jan, dec = _statements("20310201", "20310101", "20301201")
    assert _process(app, [feb, jan, dec]) is None, "the run stopped"
    said = _said(capsys)
    assert "did not load" not in said
    assert "[3/3]" in said
    assert fake.pdf_asked == 3
    assert fake.list_asked == 1, "the list decides whether the page works"
    assert app.progress.data[jan.key]["state"] == paypal_docs.State.FAILED.value
    for other in (feb, dec):
        assert (app.progress.data.get(other.key) or {}).get("state") != \
            paypal_docs.State.FAILED.value


def test_a_record_this_app_cannot_ask_for_is_never_put_down_to_the_page(
        paypal, tmp_path, monkeypatch, capsys):
    """Its date and its link disagree, so it is never asked for, even with
    PayPal's own error page in the tab and a list that does not come."""
    fake, context, page = paypal
    page.goto(STATEMENTS)
    app = _app(tmp_path, monkeypatch, context, "--resume")
    monkeypatch.setattr(app, "_already_done", lambda d: False)
    odd = paypal_docs.Document(title="Monthly Statement - January 2031", category="Statement",
                               date="2031-02-28", summary="Monthly Statement",
                               href=site.download_href("20310101"))
    assert _process(app, [odd]) is None
    assert "did not load" not in _said(capsys)
    assert fake.pdf_asked == 0 and fake.list_asked == 0
    assert app.progress.data[odd.key]["state"] == paypal_docs.State.FAILED.value


def test_a_signed_out_list_after_a_statement_did_not_come_is_a_sign_in(
        paypal, tmp_path, monkeypatch, capsys):
    fake, context, page = paypal
    fake.list_status = 401
    page.goto(STATEMENTS)
    app = _app(tmp_path, monkeypatch, context, "--resume")
    monkeypatch.setattr(app, "_already_done", lambda d: False)
    assert _process(app, _statements("20310201", "20310101")) == 0
    said = _said(capsys)
    assert "did not load" not in said
    assert "sign-in page instead of a statement" in said
    assert "[2/2]" not in said


def test_a_signed_out_list_at_login_is_a_sign_in_not_the_error_page(
        paypal, tmp_path, monkeypatch, capsys):
    fake, context, _ = paypal
    fake.list_status = 403
    app = _app(tmp_path, monkeypatch, context, "--login")
    app.cmd_login()
    said = _said(capsys)
    assert "Success" not in said and "did not load" not in said
    assert "signed out" in said and "Sign in" in said
    assert fake.list_asked == 1


def test_a_signed_out_list_at_discover_is_not_put_down_to_the_error_page(paypal):
    fake, _, page = paypal
    fake.list_status = 401
    with pytest.raises(site.SessionExpired) as got:
        site.collect_download_docs(page)
    assert not isinstance(got.value, site.PageUnavailable)


def test_a_list_fetch_that_fails_outright_on_the_error_page_stops_discover_with_a_file(
        paypal, tmp_path, monkeypatch, capsys):
    """A fetch the browser could not make at all used to leave as a
    traceback. With PayPal's own error page in the tab it is that page."""
    fake, context, _ = paypal
    fake.list_aborts = True
    app = _app(tmp_path, monkeypatch, context, "--discover")
    app.stats["mode"] = "discover"
    with pytest.raises(SystemExit) as stopped:
        app.cmd_discover()
    assert stopped.value.code == 0
    assert "PayPal's statements page did not load" in _said(capsys)
    assert len(_files(tmp_path, "failure-discover")) == 1
    assert fake.list_asked == 1 and fake.loads == 1


def test_a_business_settings_page_carrying_the_words_is_still_a_business_page(
        paypal, tmp_path, monkeypatch, capsys):
    fake, context, page = paypal
    PAGES["business_words"] = _page("<main><h1>Account access</h1><p>%s</p></main>" % GERMAN,
                                    path="/businessmanage/account/accountAccess")
    fake.lands = "business_words"
    monkeypatch.setattr(site, "REPORTS_WAIT_MS", 500, raising=False)
    monkeypatch.setattr(site, "REPORTS_SETTLE_MS", 100, raising=False)
    with pytest.raises(Exception) as got:
        site.collect_download_docs(page)
    assert not isinstance(got.value, site.PageUnavailable), got.value
    app = _app(tmp_path, monkeypatch, context, "--login")
    app.cmd_login()
    said = _said(capsys)
    assert "did not load" not in said and "Success" not in said
    assert app._business is True


def test_an_absent_list_on_the_error_page_whose_reports_page_does_not_open_still_stops(
        paypal, monkeypatch):
    """The tester's 403 in HTML beside the German error page (#284). The
    reports page is tried now, and here it does not open, so the run stops
    on the error page as it did and never as nothing found."""
    fake, _, page = paypal
    fake.list_status, fake.list_html = 403, True
    monkeypatch.setattr(site, "REPORTS_WAIT_MS", 500, raising=False)
    monkeypatch.setattr(site, "REPORTS_SETTLE_MS", 100, raising=False)
    with pytest.raises(site.PageUnavailable) as got:
        site.collect_download_docs(page)
    assert got.value.where == "/myaccount/statements/monthly"
    assert fake.loads == 1 and fake.list_asked == 1 and fake.reports_loads == 1
    assert fake.nothing_got_past_the_router()
