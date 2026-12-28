"""One bill fetched in a real browser, and the addresses it asks.

The other tests answer the page's fetch themselves, so none of them sees which
addresses the browser asks. Here the portal is a made-up site on this machine
that writes down every request. A bill's page answers as the portal's does, with
a frame and a link at the bill's PDF. A redirect, to a page of the same site or
to another one, must never be asked, a page showing another bill's PDF saves
nothing, and a session that has ended stops the run.

Every host name but this machine fails to resolve, so nothing reaches the
portal. Every value here is invented.
"""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import municipalonlinepayments_docs as app_mod
import municipalonlinepayments_site as site
from paperpull_core.testkit import text_pdf

AGENCY = "exampleville"
ACCT = "1234567-7654321"
ROOT = f"/{AGENCY}/utilities/accounts"
LIST = f"{ROOT}/transactionhistory/{ACCT}"
VIEW = f"{ROOT}/viewbill/{ACCT}/300001?tranId=90000001"
VIEW2 = f"{ROOT}/viewbill/{ACCT}/300002?tranId=90000002"
BILL = f"{ROOT}/bill/{ACCT}-300001.pdf?tranId=90000001"
BILL2 = f"{ROOT}/bill/{ACCT}-300002.pdf?tranId=90000002"
PDF = text_pdf(["Invented utility bill"])

TRANSACTIONS = """<!doctype html><title>Transactions</title>
<forge-table id="tbl_transaction_history_list">Transactions</forge-table><script>
document.getElementById('tbl_transaction_history_list').data = [
  {Date: '10/15/2026', Description: 'Bill'}, {Date: '11/14/2026', Description: 'Bill'}];
var tbl_transaction_history_list_urls = {0: '%s', 1: '%s'};
</script>""" % (VIEW, VIEW2)
SIGN_IN = "<!doctype html><title>Sign in</title><form><input name='u'><input type='password'></form>"


def shows(*pdfs):
    return "<!doctype html><title>Bill</title>" + "".join(
        f'<iframe data-src="{pdf}"></iframe><a href="{pdf}">Download</a>' for pdf in pdfs)


class Portal:
    def __init__(self):
        self.reset()

    def reset(self):
        self.asked = []          # (port, path and query) of every request
        self.answers = {LIST: (200, TRANSACTIONS), VIEW: (200, shows(BILL)),
                        VIEW2: (200, shows(BILL2)), BILL: (200, PDF), BILL2: (200, PDF)}


SITE = Portal()


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        SITE.asked.append((self.server.server_address[1], self.path))
        status, body = SITE.answers.get(self.path, (200, "another page"))
        moved = status == 302
        data = b"" if moved else body if isinstance(body, bytes) else body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/pdf" if body is PDF
                         else "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if moved:
            self.send_header("Location", body)
        self.end_headers()
        self.wfile.write(data)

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
    monkeypatch.setattr(site, "AGENCY", AGENCY)
    monkeypatch.setattr(site, "BASE", home)
    monkeypatch.setattr(site, "configure", lambda url: True)
    monkeypatch.setattr(site, "on_agency",
                        lambda url: (url or "").startswith(f"{home}/{AGENCY}/"))
    SITE.reset()
    context = browser.new_context()
    tab = context.new_page()
    tab.goto(home + LIST)
    SITE.asked.clear()
    yield tab
    context.close()


def asked(ports):
    """Every address asked of the portal, and nothing may be asked elsewhere."""
    assert not [a for a in SITE.asked if a[0] != ports[0]], SITE.asked
    return [path for _, path in SITE.asked if path != "/favicon.ico"]


def take(page, out):
    return site.download_document(page, "Bill", "2026-10-15", out, account="4321",
                                  document_id="300001-90000001")


def test_a_bill_is_taken_through_its_own_page(page, ports, tmp_path):
    out = tmp_path / "b.pdf"
    assert take(page, out) == "300001-90000001"
    assert out.read_bytes() == PDF
    assert asked(ports) == [VIEW, BILL]


@pytest.mark.parametrize("step", [VIEW, BILL], ids=["the bill page", "the PDF"])
@pytest.mark.parametrize("where", ["/otherville/utilities", f"/{AGENCY}/utilities/payments/quickpay",
                                   "/member/signout", BILL2, "elsewhere"])
def test_a_redirect_is_never_asked_and_the_bill_says_why(step, where, page, ports, tmp_path):
    """The browser asked wherever the redirect led, with the session's
    cookies on the portal's own pages, before the address was looked at. The
    open Transactions page still answers, so the session has not ended."""
    if where == "elsewhere":
        where = "http://127.0.0.1:%d/collect" % ports[1]
    SITE.answers[step] = (302, where)
    out = tmp_path / "b.pdf"
    with pytest.raises(site.Redirected):
        take(page, out)
    assert asked(ports) == ([VIEW, LIST] if step == VIEW else [VIEW, BILL, LIST])
    assert not out.exists()


@pytest.mark.parametrize("pdf", [
    BILL2,
    f"{ROOT}/bill/7654321-1234567-300001.pdf?tranId=90000001",
    f"{ROOT}/bill/{ACCT}-300001.pdf?tranId=90000009",
], ids=["another bill", "another account", "another transaction"])
def test_the_pdf_of_another_bill_is_never_asked(pdf, page, ports, tmp_path):
    SITE.answers[VIEW] = (200, shows(pdf))
    out = tmp_path / "b.pdf"
    with pytest.raises(site.OtherBill):
        take(page, out)
    assert asked(ports) == [VIEW] and not out.exists()


def test_the_bills_own_pdf_is_taken_though_another_is_linked_first(page, ports, tmp_path):
    """The first PDF linked was taken, whichever bill's it was."""
    SITE.answers[VIEW] = (200, shows(BILL2, BILL))
    assert take(page, tmp_path / "b.pdf")
    assert asked(ports) == [VIEW, BILL]


def _app(tmp_path, monkeypatch, page):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "base_url": f"https://{AGENCY}.municipalonlinepayments.com",
        "document_types": ["Statement"], "default_start_date": "", "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0}), encoding="utf-8")
    app = app_mod.App(app_mod.build_parser().parse_args(["--all", "--yes", "--config", str(cfg)]))
    monkeypatch.setattr(app, "require_base_url", lambda: None)
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    return app


@pytest.mark.parametrize("answers", [
    {VIEW2: (200, SIGN_IN)}, {VIEW2: (401, SIGN_IN)}, {VIEW2: (401, "")},
    {BILL2: (200, SIGN_IN)}, {BILL2: (401, "")},
    {VIEW2: (302, "https://exampleville.tylerportico.com/identity/x"),
     LIST: (302, "https://exampleville.tylerportico.com/identity/x")},
    {BILL2: (302, "/member/sessionexpired"), LIST: (302, "/member/sessionexpired")},
    {VIEW2: (200, "Your session is over"), LIST: (302, "/member/sessionexpired")},
], ids=["a sign-in page", "a sign-in page with 401", "401", "a sign-in page for the PDF",
        "401 for the PDF", "a redirect to sign in", "the PDF redirected to sign in",
        "no PDF and the list redirected"])
def test_a_session_that_ended_stops_the_run(answers, page, ports, tmp_path, monkeypatch, capsys):
    """The open page still showed the list, so every bill left was tried and
    marked failed. The newest bill is asked first."""
    SITE.answers.update(answers)
    app = _app(tmp_path, monkeypatch, page)
    with pytest.raises(SystemExit):
        app.cmd_run("all")
    assert VIEW not in asked(ports)
    assert app.stats["session_expired"] == 1 and app.stats["failed"] == 0
    assert "session has expired" in capsys.readouterr().out
    assert not list((tmp_path / "out").rglob("*.pdf"))


def test_a_redirected_bill_is_marked_failed_and_the_next_one_is_saved(page, ports, tmp_path,
                                                                      monkeypatch, capsys):
    SITE.answers[VIEW2] = (302, f"/{AGENCY}/utilities/payments/quickpay")
    app = _app(tmp_path, monkeypatch, page)
    app.cmd_run("all")
    assert asked(ports) == [VIEW2, LIST, VIEW, BILL]
    assert app.stats["failed"] == 1 and app.stats["statements"] == 1
    assert "does not follow it" in capsys.readouterr().out
    (failure,) = (tmp_path / "out" / "Diagnostics").glob("failure-*.json")
    assert json.loads(failure.read_text(encoding="utf-8"))["reason"] == (
        "the request was redirected and not followed")
