"""A redirect of the Transaktionen page or of a document is never followed off
the site, against a real server, since only a real one sends a redirect the
browser follows by itself (#170). Every address is invented, and every name
resolves to this computer or to nowhere.
"""
import http.server
import shutil
import ssl
import subprocess
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import scalable_site as site
from standin_mailbox import ARGS
from standin_trades import DOWNLOAD, PORTFOLIO, TRADES_URL

pw_api = pytest.importorskip("playwright.sync_api")


class Recorder(http.server.BaseHTTPRequestHandler):
    """A server that keeps every request, whatever name it was asked by."""
    log, plan = [], {}

    def _answer(self, body=b"<title>x</title>"):
        host = (self.headers.get("Host") or "").split(":")[0]
        self.log.append((host, self.path.split("?")[0]))
        where = self.plan.get(self.path.split("?")[0])
        self.send_response(302 if where else 200)
        if where:
            self.send_header("Location", where)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _answer

    def log_message(self, *a):
        pass


@pytest.fixture
def real(tmp_path):
    """A page on a real server that answers for de.scalable.capital and for
    two other names, so a redirect is the browser's own to follow."""
    if not shutil.which("openssl"):
        pytest.skip("no openssl to make a certificate")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-keyout", str(tmp_path / "k.pem"),
                    "-out", str(tmp_path / "c.pem")], check=True, capture_output=True)
    Recorder.log, Recorder.plan = [], {}
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(tmp_path / "c.pem"), str(tmp_path / "k.pem"))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    names = ", ".join("MAP %s 127.0.0.1:%d" % (n, port) for n in (
        "de.scalable.capital", "secure.scalable.capital", "evil.example"))
    args = [a for a in ARGS if not a.startswith("--host-resolver-rules")]
    with pw_api.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(headless=True, args=args + [
                "--host-resolver-rules=%s, MAP * ~NOTFOUND" % names])
        except Exception as e:
            pytest.skip("no browser to drive: %s" % e)
        page = browser.new_context(ignore_https_errors=True).new_page()
        site.forget()
        try:
            yield page
        finally:
            browser.close()
            server.shutdown()


@pytest.mark.parametrize("where, stop", [
    ("https://evil.example/x", site.ListStopped),
    ("https://secure.scalable.capital/login", site.SessionExpired),
    ("/secure-login", site.SessionExpired)])
def test_a_reload_sent_elsewhere_is_never_followed(real, where, stop):
    real.goto(TRADES_URL)
    Recorder.log.clear()
    Recorder.plan["/standin/transactions"] = where
    with pytest.raises(stop):
        site.hear_trades(real, wait_ms=3000)
    assert [x for x in Recorder.log if x[1] != "/favicon.ico"] == [
        ("de.scalable.capital", "/standin/transactions")]


@pytest.mark.parametrize("where, word", [
    ("https://evil.example/x.pdf", "other_host"), ("/broker/other.pdf", "same_host"),
    ("https://secure.scalable.capital/login", "sign_in")])
def test_a_file_sent_elsewhere_is_never_followed_and_says_where_in_a_word(real, where, word,
                                                                         monkeypatch):
    real.goto(TRADES_URL)
    Recorder.log.clear()
    Recorder.plan[DOWNLOAD + "a.pdf"] = where
    site._heard["details"] = {"T-0001": {"pending": False, "days": [], "isin": "", "documents": [
        {"id": "D-0001", "label": "", "path": DOWNLOAD + "a.pdf?id=1"}]}}
    monkeypatch.setattr(site, "hear_trades", lambda page: object())
    got = site.trade_document_bytes(real, transaction_id="T-0001", document_id="D-0001",
                                    account_ref=site.portfolio_ref(PORTFOLIO))
    assert got.outcome == site.REFUSED
    assert Recorder.log == [("de.scalable.capital", DOWNLOAD + "a.pdf")]
    assert site.trade_counts()["files"]["redirected_to_" + word] == 1
