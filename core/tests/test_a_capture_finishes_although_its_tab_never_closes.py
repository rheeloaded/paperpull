"""A capture that has its PDF goes on although a tab it opened never closes (#221).

On 0.71.0 a Wells Fargo run on Windows had its statement in its folder,
logged "saving the download event failed: FileNotFoundError", and then sat
for minutes with its record of the document never written. The download
event's own file was missing, as it is when the browser was pointed at a
folder, so the capture took the browser's file from that folder, and then
closed the tabs its press had opened with Playwright's Page.close(), which
waits until the browser says the tab is gone, with no time limit.

Here each scaffold app's own capture is pressed in a real browser started as
a program of its own with a debugging port and attached over CDP, as at
home, on a made-up statements page whose press opens a tab of the
provider's and downloads the statement. The browser is pointed at a folder,
so the capture takes the report's way, and the close of every tab but the
run's own is held inside Playwright (testkit.ClosesThatNeverFinish), so the
tab the press opened really stays open, as the Wells Fargo tab did. The
capture must have the statement in place and be done within the closing
wait (closing_tabs.WAIT_S) and a little more, where before it waited until
the hold let go.
"""
import hashlib
import importlib
import logging
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "core"))

pytest.importorskip("playwright.sync_api", reason="needs a browser")

from paperpull_core import browser as browser_launcher  # noqa: E402
from paperpull_core import closing_tabs  # noqa: E402
from paperpull_core import testkit  # noqa: E402

PROVIDER = "localhost"
HOSTS = "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1, EXCLUDE localhost"
# How long a held close is held before it is let through. A capture that
# waits for the close waits this long, far past what the test allows.
HELD_S = 60.0
# What the machine may add to the closing wait, a busy CI runner included.
SLACK_S = 8.0

PAGE = b"""<!doctype html><html><head><meta charset="utf-8"><title>Statements</title></head>
<body><main><h1>Statements</h1>
<table><tr><td>June 30, 2026</td>
<td><button id="get" type="button" style="width:220px;height:40px">Download statement</button></td>
</tr></table></main>
<script>
document.getElementById('get').addEventListener('click', () => {
  window.open('/viewer', '_blank');
  const a = document.createElement('a');
  a.href = '/doc/statement'; a.download = 'statement.pdf';
  document.body.appendChild(a); a.click();
});
</script></body></html>"""


class Provider:
    def __init__(self):
        self.statement = b""
        self.seen = []
        provider = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _send(self, data, kind, extra=()):
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                for name, value in extra:
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                path = urlsplit(self.path).path
                provider.seen.append((time.monotonic(), path))
                if path == "/statements":
                    self._send(PAGE, "text/html; charset=utf-8")
                elif path == "/viewer":
                    self._send(b"<!doctype html><title>Viewer</title><p>Your statement is ready.",
                               "text/html; charset=utf-8")
                elif path == "/doc/statement":
                    self._send(provider.statement, "application/pdf",
                               [("Content-Disposition", 'attachment; filename="statement.pdf"')])
                else:
                    self.send_error(404)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def address(self):
        return "http://%s:%d/statements" % (PROVIDER, self.port)


def has_scaffold_capture(app: Path) -> bool:
    """The capture every scaffold app shares, _catch_pdf(page, el, label,
    out_path, trace, dl_dir)."""
    import ast
    path = app / ("%s_site.py" % app.name)
    if not path.exists():
        return False
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.FunctionDef) and node.name == "_catch_pdf":
            return [a.arg for a in node.args.args][:6] == ["page", "el", "label", "out_path",
                                                           "trace", "dl_dir"]
    return False


SCAFFOLD = sorted(d for d in (REPO / "apps").iterdir()
                  if d.is_dir() and not d.name.startswith(("_", ".")) and has_scaffold_capture(d))


def site_of(app: Path):
    for name in [m for m in list(sys.modules) if m.endswith("_site") or m == "storage"]:
        del sys.modules[name]
    sys.path.insert(0, str(app))
    try:
        return importlib.import_module("%s_site" % app.name)
    finally:
        sys.path.pop(0)


@pytest.fixture(scope="module")
def provider():
    p = Provider()
    yield p
    p.httpd.shutdown()
    p.httpd.server_close()


@pytest.fixture(scope="module")
def attached(provider, tmp_path_factory):
    found = browser_launcher.browser_candidates(mode=browser_launcher.BUNDLED)
    if not found:
        pytest.skip("no browser to drive")
    try:
        with testkit.drawn_browser(found[0][1], lambda: tmp_path_factory.mktemp("profile"),
                                   args=(HOSTS,)) as url:
            yield url
    except testkit.NoDebugPort:
        pytest.skip("the browser opened no debugging port")


@pytest.fixture(scope="module")
def context(attached):
    from playwright.sync_api import sync_playwright
    driver = sync_playwright().start()
    try:
        yield driver.chromium.connect_over_cdp(attached).contexts[0]
    finally:
        driver.stop()


def test_the_apps_with_the_shared_capture_are_found():
    names = [d.name for d in SCAFFOLD]
    assert "wellsfargo" in names, names
    assert len(names) >= 10, names


@pytest.mark.parametrize("app", SCAFFOLD, ids=[d.name for d in SCAFFOLD])
def test_a_capture_that_saved_its_pdf_finishes_although_its_tab_never_closes(
        app, provider, context, attached, tmp_path, monkeypatch, caplog):
    site = site_of(app)
    monkeypatch.setattr(site, "is_safe_url", lambda url: (
        urlsplit(url).scheme == "http" and urlsplit(url).hostname == PROVIDER))
    provider.statement = testkit.text_pdf(["Made-up Bank", "Statement June 30, 2026",
                                           "For %s" % app.name])
    page = context.new_page()
    stuck = None
    try:
        page.goto(provider.address())
        staging = tmp_path / "staging"
        staging.mkdir()
        site.set_download_dir(page, staging)
        out = tmp_path / "out" / "statement.pdf"

        answers = []
        real_take = site._take_download

        def take(*args, **kwargs):
            said = real_take(*args, **kwargs)
            answers.append((said, time.monotonic()))
            return said

        monkeypatch.setattr(site, "_take_download", take)
        stuck = testkit.ClosesThatNeverFinish(monkeypatch, release_after=HELD_S)
        stuck.stick_every_tab_but([page])
        before = {t["id"] for t in testkit.tabs_of(attached)}

        caplog.set_level(logging.INFO)
        started = time.monotonic()
        took = site._catch_pdf(page, page.query_selector("#get"), "Download statement", out, [], staging)
        ended = time.monotonic()

        assert took is True
        took_at = [at for said, at in answers if said]
        assert [said for said, _ in answers if said] == ["folder"], (
            "the capture took the statement another way than the report's, %r, so this "
            "test no longer shows #221" % answers)
        assert "saving the download event failed: FileNotFoundError" in caplog.text
        assert ended - took_at[0] <= closing_tabs.WAIT_S + SLACK_S, (
            "%.1f s passed between the statement landing and the capture being done, "
            "waiting on a tab that never closed" % (ended - took_at[0]))
        assert hashlib.sha256(out.read_bytes()).hexdigest() == \
            hashlib.sha256(provider.statement).hexdigest()
        assert not any(p.suffix.lower() == ".pdf" for p in staging.iterdir())
        assert stuck.held >= 1, "nothing was held, so the double no longer covers the close"
        opened = [t for t in testkit.tabs_of(attached) if t["id"] not in before]
        assert any("/viewer" in t.get("url", "") for t in opened), (
            "the tab the press opened is gone, so its close was not held")
        assert "still open" in caplog.text
        assert not page.is_closed()
        assert page.url == provider.address()
        assert ended - started < HELD_S
    finally:
        if stuck is not None:
            stuck.release()
        for tab in list(context.pages):
            if tab is not page and not tab.is_closed():
                try:
                    tab.close()
                except Exception:
                    pass
        try:
            page.close()
        except Exception:
            pass
