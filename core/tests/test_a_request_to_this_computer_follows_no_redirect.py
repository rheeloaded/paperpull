"""open_local never follows a redirect (#302).

Whatever listens on a debugging port can answer a request with a redirect to
another host. A request meant to stay on this computer must not leave it, so
a redirect is an error, and the port is then reported as not answering.

Two throwaway servers on 127.0.0.1, one answering 302 to the other, which
records whether anything reached it. No browser is needed.
"""
import http.server
import threading

import pytest

from paperpull_core import browser


class _Quiet(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass


def _serve(handler):
    server = http.server.HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def pair():
    reached = []

    class Elsewhere(_Quiet):
        def do_GET(self):
            reached.append(self.path)
            body = b'{"webSocketDebuggerUrl": "ws://x"}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    other = _serve(Elsewhere)

    class Redirects(_Quiet):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:%d/json/version" % other.server_port)
            self.send_header("Content-Length", "0")
            self.end_headers()

    first = _serve(Redirects)
    yield first.server_port, reached
    first.shutdown()
    other.shutdown()


def test_a_redirect_is_not_followed(pair):
    port, reached = pair
    with pytest.raises(OSError):
        browser.open_local("http://127.0.0.1:%d/json/version" % port, timeout=3)
    assert reached == []


def test_a_redirecting_port_is_not_reachable(pair):
    port, reached = pair
    assert browser.wait_for_debug_port(str(port), timeout=1.0) is False
    assert reached == []
