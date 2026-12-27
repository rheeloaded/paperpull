"""One statement fetched in a real browser, and the addresses it asks.

The other tests answer the page's fetch themselves, so none of them sees which
addresses the browser asks. Here the portal is a made-up site on this machine
that writes down every request. It answers a statement with a Generating
Document page whose script moves on to a second step, and that step's page
names the PDF. That second step is assumed here, since no one has yet seen
whether the portal names the PDF there or sends a redirect to it. A redirect, to a page of the same site or to another
one, must never be asked, and a sign-in page in place of an answer stops the run.

Every host name but this machine fails to resolve, so nothing reaches
WelcomeLink. Every value here is invented.
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import welcomelink_docs as app_mod
import welcomelink_site as site
from paperpull_core.testkit import text_pdf

G1 = "0a1b2c3d-1111-4a2b-8c3d-000000000001"
G2 = "0a1b2c3d-2222-4a2b-8c3d-000000000002"
OCTOBER = "2026 October - Monthly Statement"
SEPTEMBER = "2026 September - Monthly Statement"
PDF = text_pdf(["Invented HOA statement"])
PDF_PATH = "/minLib/couponPrototype/123456789012345678901_09-20-26.pdf"
STEP = "/view/statement.cfm"

ACCOUNT = """<!doctype html><title>Account</title><script>var ftk = 'token=invented';</script>
<div class="accountDiv"></div><div class="statement-list">
<div class="panel-heading">e-Statements - 98765432</div><ul class="list-group">
<li><a href="#" data-statementguid="%s">%s</a></li>
<li><a href="#" data-statementguid="%s">%s</a></li></ul></div>""" % (G1, OCTOBER, G2, SEPTEMBER)
GENERATING = """<!doctype html><title>Generating Document</title><script>
var Delay = 1; setTimeout(function () { window.location.href = 'statement.cfm?token=invented&step=2'; }, Delay);
</script>"""
READY = "<!doctype html><script>window.location.href = '%s';</script>" % PDF_PATH
SIGN_IN = "<!doctype html><title>Sign in</title><form><input name='u'><input type='password'></form>"


class Portal:
    def __init__(self):
        self.asked = []          # (port, path) of every request
        self.first = None        # what the first step answers in place of its page
        self.second = None       # and the second


SITE = Portal()


class _Handler(BaseHTTPRequestHandler):
    def _send(self, status, data, ctype="text/html; charset=utf-8", **headers):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        parts = urlsplit(self.path)
        SITE.asked.append((self.server.server_address[1], parts.path))
        if parts.path in ("/account.cfm", "/name/"):
            return self._send(200, ACCOUNT.encode())
        if parts.path == PDF_PATH:
            return self._send(200, PDF, "application/pdf")
        if parts.path != STEP:
            return self._send(200, b"another page")
        second = "step" in parse_qs(parts.query)
        instead = SITE.second if second else SITE.first
        if instead is None:
            return self._send(200, (READY if second else GENERATING).encode())
        status, body = instead
        if status == 302:
            return self._send(302, b"", Location=body)
        self._send(status, body.encode())

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def ports():
    servers = [ThreadingHTTPServer(("127.0.0.1", 0), _Handler) for _ in range(2)]
    for httpd in servers:
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield [httpd.server_address[1] for httpd in servers]
    for httpd in servers:
        httpd.shutdown()
        httpd.server_close()


@pytest.fixture(scope="module")
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as driver:
        try:
            started = driver.chromium.launch(
                args=["--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"])
        except pw.Error as exc:
            pytest.skip(f"no browser to drive: {exc}")
        yield started
        started.close()


@pytest.fixture
def page(browser, ports, monkeypatch):
    home = "http://127.0.0.1:%d" % ports[0]
    monkeypatch.setattr(site, "is_safe_url", lambda url: (url or "").startswith(home + "/"))
    SITE.first = SITE.second = None
    context = browser.new_context()
    tab = context.new_page()
    tab.goto(home + "/account.cfm")
    SITE.asked.clear()
    yield tab
    context.close()


def asked(ports):
    """Every path asked of the portal, and nothing may be asked elsewhere."""
    assert not [a for a in SITE.asked if a[0] != ports[0]], SITE.asked
    return [path for _, path in SITE.asked if path != "/favicon.ico"]


def take(page, out):
    return site.download_document(page, OCTOBER, "2026-10-01", out, account="5432",
                                  document_id=G1)


def test_a_statement_is_taken_through_its_two_steps(page, ports, tmp_path):
    out = tmp_path / "s.pdf"
    assert take(page, out) == G1
    assert out.read_bytes() == PDF
    assert asked(ports) == [STEP, STEP, PDF_PATH]


@pytest.mark.parametrize("step", ["first", "second"])
@pytest.mark.parametrize("where", ["/logout.cfm", "/preferences.cfm?paperless=0", PDF_PATH,
                                   "elsewhere"])
def test_a_redirect_is_never_asked_and_the_statement_says_why(step, where, page, ports, tmp_path):
    """The browser asked wherever the redirect led, with the session's
    cookies on the portal's own pages, before the address was looked at. A
    redirect to the PDF itself reads the same from inside the page, so it
    is not asked either."""
    if where == "elsewhere":
        where = "http://127.0.0.1:%d/collect" % ports[1]
    setattr(SITE, step, (302, where))
    out = tmp_path / "s.pdf"
    with pytest.raises(site.Redirected):
        take(page, out)
    assert asked(ports) == ([STEP] if step == "first" else [STEP, STEP])
    assert not out.exists()


def test_the_first_address_is_the_portals_whatever_page_is_open(page, ports, tmp_path):
    """A management company's own address on the portal is a folder, and the
    first step was asked for inside it."""
    page.goto("http://127.0.0.1:%d/name/" % ports[0])
    SITE.asked.clear()
    assert take(page, tmp_path / "s.pdf") == G1
    assert asked(ports) == [STEP, STEP, PDF_PATH]


def _app(tmp_path, monkeypatch, page):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "document_types": ["Statement"], "default_start_date": "",
        "delay_min_seconds": 0, "delay_max_seconds": 0}), encoding="utf-8")
    app = app_mod.App(app_mod.build_parser().parse_args(["--all", "--yes", "--config", str(cfg)]))
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    return app


@pytest.mark.parametrize("step,status", [("first", 200), ("first", 401), ("second", 200)])
def test_a_sign_in_page_in_place_of_a_statement_stops_the_run(step, status, page, ports, tmp_path,
                                                              monkeypatch, capsys):
    """The open page still showed the list, so every statement left was
    tried and marked failed."""
    setattr(SITE, step, (status, SIGN_IN))
    app = _app(tmp_path, monkeypatch, page)
    with pytest.raises(SystemExit):
        app.cmd_run("all")
    assert asked(ports) == ([STEP] if step == "first" else [STEP, STEP])
    assert app.stats["session_expired"] == 1 and app.stats["failed"] == 0
    assert "session has expired" in capsys.readouterr().out
    assert not list((tmp_path / "out").rglob("*.pdf"))


def test_a_redirected_statement_is_marked_failed_and_the_next_one_is_tried(page, ports, tmp_path,
                                                                           monkeypatch, capsys):
    SITE.first = (302, "/logout.cfm")
    app = _app(tmp_path, monkeypatch, page)
    app.cmd_run("all")
    assert asked(ports) == [STEP, STEP]
    assert app.stats["failed"] == 2
    assert "does not follow it" in capsys.readouterr().out
    assert all("does not follow it" in rec["notes"] for rec in app.progress.data.values())
    (failure,) = (tmp_path / "out" / "Diagnostics").glob("failure-*.json")
    assert json.loads(failure.read_text(encoding="utf-8"))["reason"] == (
        "the request was redirected and not followed")
