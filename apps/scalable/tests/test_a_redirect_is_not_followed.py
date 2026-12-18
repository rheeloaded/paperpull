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
import time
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
    log, plan, stuck = [], {}, threading.Event()

    def _answer(self, body=b"<title>x</title>"):
        if self.path.split("?")[0] in self.plan.get("never_end", ()):
            # The head and a first piece come, and the rest never does.
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"[")
            self.wfile.flush()
            self.stuck.wait(8)
            return
        if self.path.split("?")[0] == self.plan.get("slow"):
            time.sleep(self.plan.get("slow_for", 1.2))
        host = (self.headers.get("Host") or "").split(":")[0]
        self.log.append((host, self.path.split("?")[0]))
        where = self.plan.get(self.path.split("?")[0])
        self.send_response(302 if where else 200)
        if where:
            self.send_header("Location", where)
        if self.path.split("?")[0] == self.plan.get("pdf"):
            body = b"%PDF-1.4 invented"
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer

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
    Recorder.stuck.clear()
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
            Recorder.stuck.set()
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


def test_a_reload_still_pending_at_the_end_is_ended_before_its_late_redirect(real, monkeypatch):
    """The look for a sign-in page waits for a pending load, up to its own
    deadline. Here it has given up, and the answer comes after that."""
    real.goto(TRADES_URL)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    Recorder.log.clear()
    Recorder.plan.update(slow="/standin/transactions", slow_for=3)
    Recorder.plan["/standin/transactions"] = "https://evil.example/x"
    with pytest.raises(site.ListStopped):
        site.hear_trades(real, wait_ms=300)
    real.wait_for_timeout(4500)
    assert [x for x in Recorder.log if x[1] != "/favicon.ico"] == [
        ("de.scalable.capital", "/standin/transactions")]
    assert real.url == TRADES_URL


@pytest.mark.parametrize("where, word", [
    ("https://evil.example/x.pdf", "other_host"), ("/broker/other.pdf", "same_host"),
    ("https://secure.scalable.capital/login", "sign_in")])
def test_a_file_sent_elsewhere_is_never_followed_and_says_where_in_a_word(real, where, word,
                                                                         monkeypatch):
    real.goto(TRADES_URL)
    Recorder.log.clear()
    Recorder.plan[DOWNLOAD + "a.pdf"] = where
    site._heard["details"] = {"T-0001": {"pending": False, "date": "", "days": [], "isin": "",
                                        "whole": True, "documents": [
        {"id": "D-0001", "label": "", "path": DOWNLOAD + "a.pdf?id=1"}]}}
    monkeypatch.setattr(site, "_hear_again", lambda page: [{}])
    got = site.trade_document_bytes(real, transaction_id="T-0001", document_id="D-0001",
                                    account_ref=site.portfolio_ref(PORTFOLIO))
    assert got.outcome == site.REFUSED
    assert Recorder.log == [("de.scalable.capital", DOWNLOAD + "a.pdf")]
    assert site.trade_counts()["files"]["redirected_to_" + word] == 1
    # The page is handed a redirect it was told not to follow as no status.
    # The one the tab saw is told, and the address and its words are not.
    assert site.trade_counts()["answers"] == {"last_status": 302, "type_none": 1}


def _asked(real, monkeypatch, path):
    real.goto(TRADES_URL)
    Recorder.log.clear()
    site._heard["details"] = {"T-0001": {"pending": False, "date": "", "days": [], "isin": "",
                                        "whole": True, "documents": [
        {"id": "D-0001", "label": "", "path": path}]}}
    monkeypatch.setattr(site, "_hear_again", lambda page: [{}])
    return site.trade_document_bytes(real, transaction_id="T-0001", document_id="D-0001",
                                     account_ref=site.portfolio_ref(PORTFOLIO))


def test_a_file_sent_on_to_its_name_is_followed_once(real, monkeypatch):
    """The address an answer gives holds no file name, and the browser's
    download history showed one (#170)."""
    Recorder.plan.update({DOWNLOAD[:-1]: DOWNLOAD + "a.pdf?id=1",
                          "pdf": DOWNLOAD + "a.pdf"})
    got = _asked(real, monkeypatch, DOWNLOAD[:-1] + "?id=1")
    assert got.outcome == site.SAVED and got.data.startswith(b"%PDF-")
    assert Recorder.log == [("de.scalable.capital", DOWNLOAD[:-1]),
                            ("de.scalable.capital", DOWNLOAD + "a.pdf")]


@pytest.mark.parametrize("second, word", [
    ("https://evil.example/x.pdf", "other_host"), (DOWNLOAD + "b.pdf?id=1", "same_host"),
    (DOWNLOAD[:-1] + "?id=1", "same_host")])
def test_a_second_redirect_of_a_file_is_never_followed(real, monkeypatch, second, word):
    Recorder.plan.update({DOWNLOAD[:-1]: DOWNLOAD + "a.pdf?id=1", DOWNLOAD + "a.pdf": second})
    got = _asked(real, monkeypatch, DOWNLOAD[:-1] + "?id=1")
    assert got.outcome == site.REFUSED
    assert Recorder.log == [("de.scalable.capital", DOWNLOAD[:-1]),
                            ("de.scalable.capital", DOWNLOAD + "a.pdf")]
    assert site.trade_counts()["files"]["redirected_to_" + word] == 1


@pytest.mark.parametrize("onward, slow", [
    ("a.pdf?id=2", False), ("a.pdf", False), ("a.pdf?id=1&id=2", False), ("a.pdf?id=&id=1", False), ("a.pdf?id=1", True)])
def test_a_file_is_not_followed_to_another_id_or_once_told_to_slow_down(real, monkeypatch,
                                                                         onward, slow):
    Recorder.plan.update({DOWNLOAD[:-1]: DOWNLOAD + onward, "pdf": DOWNLOAD + "a.pdf"})
    leads_to = site.redirects.leads_to

    def then_slow(*a):
        site._heard["slow_down"] = slow
        return leads_to(*a)
    monkeypatch.setattr(site.redirects, "leads_to", then_slow)
    assert _asked(real, monkeypatch, DOWNLOAD[:-1] + "?id=1").outcome == site.REFUSED
    assert Recorder.log == [("de.scalable.capital", DOWNLOAD[:-1])]


def test_a_body_that_never_ends_is_given_up_at_the_deadline(real, monkeypatch):
    monkeypatch.setattr(site, "ASK_MS", 500, raising=False)
    monkeypatch.setattr(site, "FILE_MS", 500, raising=False)
    real.goto(TRADES_URL)
    data, file = "/broker/api/data", DOWNLOAD + "a.pdf"
    Recorder.plan["never_end"] = (data, file)
    began = time.monotonic()
    trades = site.Trades("de.scalable.capital", PORTFOLIO, "https://de.scalable.capital" + data, {},
                         {"variables": {"personId": "x"}}, None)
    with pytest.raises(site.ListStopped) as stop:
        site._ask(real, trades, site.DETAILS_OPERATION, site.DETAILS_QUESTION, {})
    assert "in time" in str(stop.value)
    assert site._ask_file(real, "https://de.scalable.capital" + file, site.FILE_MS)["timeout"] is True
    assert time.monotonic() - began < 5
    assert site.trade_counts()["details"] == {"timeout": 1}


def test_a_mailbox_document_has_no_deadline_of_ours(real, monkeypatch):
    monkeypatch.setattr(site, "FILE_MS", 300)
    real.goto(TRADES_URL)
    Recorder.plan["slow"] = "/broker/api/mailbox.pdf"
    got = site._ask_file(real, "https://de.scalable.capital/broker/api/mailbox.pdf")
    assert got["status"] == 200 and not got.get("timeout") and got["b64"]
