"""Activity and a bill's print page, read in a real browser by the scripts
the site layer runs inside the page, and drawn by the real inert render.

The unit tests answer those scripts themselves and mock the render, so
none of the inlining ran. Here CivicPay Online is a made-up site on this
machine. Activity draws the transaction table, and each bill's print page
links stylesheets and images of every kind the inlining has rules for: its
own, one on another host, one behind a redirect, one that closes its style
element and imports another, one that is too big, and one with a password
rule. The app attaches over CDP as it does at home, and every other host
name fails to resolve, so nothing reaches Tualatin Water. Every number,
date and amount is invented.
"""
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import tualatin_docs as app_mod
import tualatin_site as site
from paperpull_core import browser as browser_launcher
from paperpull_core import testkit

HOST = "tualatin.merchanttransact.test"
OTHER = "other.merchanttransact.test"
HOSTS = ("--host-resolver-rules=MAP %s 127.0.0.1, MAP %s 127.0.0.1, MAP * ~NOTFOUND , "
         "EXCLUDE 127.0.0.1" % (HOST, OTHER))
COOKIE = "CivicSession=fake-browser-session"

# Newest first, as (Activity's date, ISO, bill number).
BILLS = [("09/30/2026", "2026-09-30", "10000003"), ("08/31/2026", "2026-08-31", "10000002"),
         ("07/31/2026", "2026-07-31", "10000001")]
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")

ACTIVITY = """<!doctype html><html><head><title>Activity</title></head><body><main>
<h1>Account 987654-321</h1>%(filter)s
<table><thead><tr><th>Transaction Date</th><th>Transaction Type</th><th>Description</th>
<th>Amount</th><th>Balance</th></tr></thead><tbody>%(rows)s</tbody></table>%(pager)s
</main></body></html>"""

PRINT = """<!doctype html><html><head><title>My Bill</title>
<link rel="stylesheet" href="/css/bill.css">
<link rel="stylesheet" href="http://%(other)s/css/evil.css">
<link rel="stylesheet" href="http://%(host)s:%(port)d/css/bill.css">
<link rel="stylesheet" href="/css/breakout.css">
<link rel="stylesheet" href="/css/big.css">
<link rel="stylesheet" href="/css/big2.css">%(extra)s
</head><body><img src="/img/logo.png"><img src="http://%(other)s/img/track.png">
<h2>Bill Details</h2><p>Billing Date</p><p>%(billed)s</p><p>Due Date</p><p>10/20/2026</p>
<p>Total Amount Due</p><p>$100.00</p><p>%(amp)s</p>%(imgs)s<script>document.title = 'ran';</script></body></html>"""
# A stylesheet that makes the bill a short box with its overflow hidden
# and its lines gone, as a screen stylesheet might.
SHORT_BOX = b"body { height: 30px; overflow: hidden } p { display: none }"
STALL = 15


class FakePortal:
    def __init__(self):
        self.reset()

    def reset(self):
        # Every request, as (method, host, path).
        self.seen = []
        self.extra_type = ""
        self.pager = ""
        self.filter = ""
        self.big = 4000
        # The bill number whose print page gives another Billing Date.
        self.other_date_for = ""
        self.print_redirect = False
        # The bill number whose print page alone is answered with a
        # redirect to the sign-in page, and whether a print page answered
        # that way ends the session, so Activity goes to the sign-in page
        # from then on.
        self.refuse_print_of = ""
        self.sign_out_at_print = False
        self.ended = False
        # The port of a second server on the portal's own host name.
        self.other_port = 0
        # More <link> elements in each print page's head, and how many "&"
        # its last line holds.
        self.extra_links = ""
        self.amp = 0
        # More of Activity, after its table.
        self.activity_extra = ""
        # More <img> elements at the end of each print page's body.
        self.extra_imgs = ""
        # The size of /css/fill.css, a stylesheet that spends the budget.
        self.fill = 0
        # The bytes each answer with no Content-Length got out before its
        # connection was closed, by path.
        self.sent = {}
        # Bill numbers Activity no longer lists, its rolling window having
        # moved on. Their print pages are still served.
        self.dropped = set()


SITE = FakePortal()


def _rows():
    out = ['<tr><td>10/05/2026</td><td>Payment</td><td>Online payment</td><td>($10.00)</td><td>$0.00</td></tr>']
    for shown, _, number in BILLS:
        if number in SITE.dropped:
            continue
        out.append('<tr><td>%s</td><td>Billing</td><td><a href="/secure/MyBill/%s">Billing</a></td>'
                   '<td>$100.00</td><td>$100.00</td></tr>' % (shown, number))
    if SITE.extra_type:
        out.append('<tr><td>06/30/2026</td><td>%s</td><td></td><td>$1.00</td><td>$1.00</td></tr>' % SITE.extra_type)
    return "".join(out)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, status, data, ctype, headers=()):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _host(self):
        return (self.headers.get("Host") or "").split(":")[0]

    def _redirect(self, to):
        self.send_response(302)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path = urlsplit(self.path).path
        SITE.seen.append(("GET", self._host(), path))
        if self._host() != HOST:
            return self._send(200, b"body { color: red }", "text/css")
        if path == "/secure/Activity" and SITE.ended:
            return self._redirect("/LoginRedirect.aspx")
        if path == "/LoginRedirect.aspx":
            return self._send(200, b"<!doctype html><title>Sign in</title><input type=password>",
                              "text/html; charset=utf-8")
        if path == "/secure/Activity":
            html = ACTIVITY % {"rows": _rows(), "pager": SITE.pager + SITE.activity_extra,
                               "filter": SITE.filter}
            return self._send(200, html.encode(), "text/html; charset=utf-8",
                              [("Set-Cookie", COOKIE + "; Path=/")])
        if COOKIE not in (self.headers.get("Cookie") or ""):
            return self._redirect("/LoginRedirect.aspx")
        for shown, iso, number in BILLS:
            if path == "/secure/MyBill/%s/Print" % number:
                if SITE.print_redirect or number == SITE.refuse_print_of:
                    SITE.ended = SITE.sign_out_at_print
                    return self._redirect("/LoginRedirect.aspx")
                billed = "1/15/2026" if number == SITE.other_date_for else shown.lstrip("0").replace("/0", "/")
                port = self.server.server_address[1]
                page = PRINT % {"other": "%s:%d" % (OTHER, port), "host": HOST,
                                "port": SITE.other_port, "billed": billed,
                                "extra": SITE.extra_links, "amp": "&" * SITE.amp,
                                "imgs": SITE.extra_imgs}
                return self._send(200, page.encode(),
                                  "text/html; charset=utf-8")
        if path == "/css/bill.css":
            # The live bill's stylesheet draws some of its labels in capitals.
            return self._send(200, b'h2 { color: #036 } input[type="password"] { border: 1px solid }'
                                   b' p { text-transform: uppercase }', "text/css")
        if path == "/css/moved.css":
            return self._redirect("/css/bill.css")
        if path == "/css/breakout.css":
            return self._send(200, b'@import url("/css/imported.css"); @\\69mport url("/css/imported.css");'
                                   b' @i\\6dport url("/css/imported.css"); @imp@import;ort url("/css/imported.css");'
                                   b' @imp@x\\;ort url("/css/imported.css");'
                                   b' p { margin: 0 } </style><h1>BROKE OUT</h1><style>', "text/css")
        if path == "/css/spaced.css":
            # Labels in capitals with their letters spaced apart, as the
            # Server's fonts drew the Billing Date (#250).
            return self._send(200, b"p { text-transform: uppercase; letter-spacing: 2px }", "text/css")
        if path in ("/css/screen.css", "/css/print.css"):
            return self._send(200, SHORT_BOX, "text/css")
        if path.startswith("/img/silent"):
            # Nothing at all for STALL seconds, not even headers.
            time.sleep(STALL)
            self.close_connection = True
            return
        if path == "/css/fill.css":
            return self._send(200, b"/*" + b"x" * SITE.fill + b"*/", "text/css")
        if path == "/css/stall.css" or path.startswith("/img/stall"):
            # Its headers, then nothing for STALL seconds, then the
            # connection closes with its body never sent.
            self.send_response(200)
            self.send_header("Content-Type", "text/css" if path.endswith(".css") else "image/png")
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.flush()
            time.sleep(STALL)
            self.close_connection = True
            return
        if path.startswith("/css/huge"):
            # 5 MB with no Content-Length, ended by closing the connection.
            self.send_response(200)
            self.send_header("Content-Type", "text/css")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            try:
                for _ in range(80):
                    self.wfile.write(b"/*" + b"x" * 65530 + b"*/")
                    self.wfile.flush()
                    SITE.sent[path] = SITE.sent.get(path, 0) + 65534
                    time.sleep(0.01)
            except OSError:
                pass
            return
        if path in ("/css/big.css", "/css/big2.css"):
            return self._send(200, b"/*" + b"x" * SITE.big + b"*/", "text/css")
        if path == "/img/logo.png":
            return self._send(200, PNG, "image/png")
        self.send_error(404)

    def log_message(self, *args):
        pass


class _OtherPort(_Handler):
    """The portal's host name on another port, which is not its origin."""

    def do_GET(self):
        SITE.seen.append(("GET", "another port", urlsplit(self.path).path))
        self._send(200, b"body { color: red }", "text/css")


def _serve(handler):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


_other_port = [0]


@pytest.fixture(scope="module")
def server():
    httpd, other = _serve(_Handler), _serve(_OtherPort)
    _other_port[0] = other.server_address[1]
    yield httpd.server_address[1]
    for h in (httpd, other):
        h.shutdown()
        h.server_close()


@pytest.fixture(scope="module")
def browser_exe():
    pytest.importorskip("playwright.sync_api")
    found = browser_launcher.browser_candidates(mode=browser_launcher.BUNDLED)
    if not found:
        pytest.skip("no browser to drive")
    return found[0][1]


@pytest.fixture(scope="module")
def attached(browser_exe, server, tmp_path_factory):
    try:
        with testkit.drawn_browser(browser_exe, lambda: tmp_path_factory.mktemp("attached-profile"),
                                   args=(HOSTS,)) as url:
            yield url
    except testkit.NoDebugPort:
        pytest.skip("the browser opened no debugging port")


@pytest.fixture
def drawn(monkeypatch):
    """The HTML each bill is drawn from, as the real inert render gets it."""
    from paperpull_core import receipt_pdf
    got, real = [], receipt_pdf.print_html_inert_to_pdf

    def draw(page, html, out_path, base=None):
        got.append(html)
        return real(page, html, out_path, base=base)
    monkeypatch.setattr(receipt_pdf, "print_html_inert_to_pdf", draw)
    return got


@pytest.fixture(autouse=True)
def fake_portal(server, monkeypatch):
    """CivicPay Online is the made-up site, on plain http."""
    SITE.reset()
    SITE.other_port = _other_port[0]
    base = "http://%s:%d" % (HOST, server)
    monkeypatch.setattr(site, "BASE", base)
    for name in ("DOCUMENTS_URL", "STATEMENTS_URL", "BILLING_URL"):
        monkeypatch.setattr(site, name, base + site.DOCUMENTS_PATH)
    for name in ("home", "login", "documents", "statements"):
        monkeypatch.setitem(site.URLS, name, base + site.DOCUMENTS_PATH)
    monkeypatch.setattr(site, "is_safe_url", lambda url: urlsplit(url or "").hostname == HOST)
    return SITE


def config_for(tmp_path, cdp_url):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "launched-profile"), "cdp_url": cdp_url,
        "document_types": ["Statement"], "default_start_date": "",
        "delay_min_seconds": 0, "delay_max_seconds": 0}), encoding="utf-8")
    return cfg


def run(tmp_path, cdp_url, capsys, *command):
    try:
        ended = ("returned", app_mod.main([*command, "--config", str(config_for(tmp_path, cdp_url))]))
    except SystemExit as e:
        ended = ("exit", e.code)
    return ended, capsys.readouterr().out


def folded(out):
    return " ".join(out.split())


def saved(tmp_path):
    folder = tmp_path / "out" / "Statements"
    return sorted(folder.rglob("*.pdf")) if folder.exists() else []


def text_of(pdf):
    from pypdf import PdfReader
    return " ".join(p.extract_text() or "" for p in PdfReader(str(pdf)).pages)


def asked(path, host=HOST):
    return sum(1 for s in SITE.seen if s == ("GET", host, path))


def their_tab(attached, server):
    theirs = testkit.open_tab(attached, "http://%s:%d/secure/Activity" % (HOST, server), "Activity")
    testkit.keep_only(attached, {theirs})


def test_every_bill_is_drawn_from_its_own_page_with_only_its_own_look(attached, server, tmp_path,
                                                                      capsys, drawn):
    """Each print page is drawn as a PDF. Its own stylesheet and image are
    written in, and a password rule in that stylesheet does not make it a
    sign-in page. The stylesheet on another host and the one it imports
    are never fetched, the one that
    closes its style element does not draw into the bill, and the render
    itself asks the portal for nothing."""
    their_tab(attached, server)
    SITE.seen.clear()

    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert ended[1] in (0, None), folded(out)
    assert len(drawn) == 3, folded(out)
    for html in drawn:
        assert "h2 { color: #036 }" in html and "data:image/png;base64," in html
        assert "@import" not in html and "69mport" not in html and "6dport" not in html
        assert "</style><h1>" not in html
        assert "\\3c /style>" in html
    pdfs = saved(tmp_path)
    assert len(pdfs) == 3, folded(out)
    for pdf in pdfs:
        text = text_of(pdf)
        assert "Bill Details" in text and "TOTAL AMOUNT DUE" in text, text
        assert "BROKE OUT" not in text, text
    assert asked("/css/bill.css") == 3, SITE.seen
    assert asked("/img/logo.png") == 3, SITE.seen
    assert asked("/css/imported.css") == 0, SITE.seen
    assert not any(s[1] in (OTHER, "another port") for s in SITE.seen), SITE.seen


def stylesheet_left_out(caplog):
    return sum("a stylesheet of the bill" in r.getMessage() for r in caplog.records)


def test_a_stylesheet_over_the_budget_fails_the_bill(attached, server, tmp_path, capsys,
                                                    monkeypatch, caplog, drawn):
    """Two stylesheets each well under the limit, which together are over
    it. The second is left out, so the bill is not drawn or kept and the
    next run asks for it again, and the run's log says so. Nothing is asked
    for after it."""
    monkeypatch.setattr(site, "MAX_PAGE_BYTES", 60_000)
    SITE.big = 35_000
    their_tab(attached, server)

    with caplog.at_level("WARNING", logger="tualatin_docs.site"):
        ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert saved(tmp_path) == [] and drawn == [], folded(out)
    assert out.count("Nothing was saved, and the next run tries it again") == len(BILLS), folded(out)
    assert stylesheet_left_out(caplog) == 3, caplog.text[-2000:]
    assert asked("/css/big.css") == 3 and asked("/css/big2.css") == 3, SITE.seen
    assert asked("/img/logo.png") == 0, SITE.seen


def test_a_stylesheet_behind_a_redirect_is_not_followed_and_fails_the_bill(attached, server, tmp_path,
                                                                         capsys, caplog, drawn):
    SITE.extra_links = '<link rel="stylesheet" href="/css/moved.css">'
    their_tab(attached, server)

    with caplog.at_level("WARNING", logger="tualatin_docs.site"):
        ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert saved(tmp_path) == [] and drawn == [], folded(out)
    assert stylesheet_left_out(caplog) == 3, caplog.text[-2000:]
    assert asked("/css/moved.css") == 3, SITE.seen
    # Nothing more is asked for once a stylesheet is left out.
    assert asked("/img/logo.png") == 0, SITE.seen
    assert asked("/css/bill.css") == 3, SITE.seen


def test_no_stylesheet_after_one_left_out_is_asked_for(attached, server, tmp_path, capsys, caplog,
                                                       drawn):
    """A stylesheet left out for an answer that is not one, a 404 say,
    fails the bill whatever comes after it, so a stylesheet linked after it
    is never asked for."""
    SITE.extra_links = ('<link rel="stylesheet" href="/css/missing.css">'
                        '<link rel="stylesheet" href="/css/screen.css">')
    their_tab(attached, server)

    with caplog.at_level("WARNING", logger="tualatin_docs.site"):
        ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert saved(tmp_path) == [] and drawn == [], folded(out)
    assert stylesheet_left_out(caplog) == 3, caplog.text[-2000:]
    assert asked("/css/missing.css") == 3, SITE.seen
    assert asked("/css/screen.css") == 0 and asked("/img/logo.png") == 0, SITE.seen
    assert not list((tmp_path / "out").rglob("*.drawing"))


def test_a_print_page_of_another_billing_date_is_not_saved(attached, server, tmp_path, capsys):
    SITE.other_date_for = BILLS[1][2]
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert len(saved(tmp_path)) == 2, folded(out)
    assert out.count("Nothing was saved, and the next run tries it again") == 1, folded(out)


def test_a_redirect_on_a_print_page_and_on_activity_after_it_stops_the_run_as_signed_out(
        attached, server, tmp_path, capsys):
    """The session ends as the first bill is asked for. Its print page and
    Activity read again after it both go to the sign-in page, so the run
    stops as signed out at that bill, and no other bill is asked for."""
    SITE.print_redirect = SITE.sign_out_at_print = True
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert "answered as signed out" in folded(out), folded(out)
    assert "Nothing was saved" not in out, folded(out)
    assert saved(tmp_path) == []
    assert sum(asked("/secure/MyBill/%s/Print" % number) for _, _, number in BILLS) == 1, SITE.seen


@pytest.mark.parametrize("refused", ["10000002", "every bill"])
def test_print_pages_refused_while_activity_still_reads_fail_alone(attached, server, tmp_path, capsys,
                                                                   refused):
    """A print page answered with a redirect to the sign-in page while
    Activity still reads is that bill's own refusal. It fails alone and the
    run goes on to the other bills, where it used to stop at that bill on
    every run and every Continue (#124)."""
    if refused == "every bill":
        SITE.print_redirect = True
    else:
        SITE.refuse_print_of = refused
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    failed = len(BILLS) if refused == "every bill" else 1
    assert "signed out" not in out, folded(out)
    assert out.count("Nothing was saved, and the next run tries it again") == failed, folded(out)
    assert len(saved(tmp_path)) == len(BILLS) - failed, folded(out)
    for _, _, number in BILLS:
        assert asked("/secure/MyBill/%s/Print" % number) == 1, SITE.seen
    assert asked("/LoginRedirect.aspx") == 0, SITE.seen
    attempts = list((tmp_path / "out").rglob("download-attempt.json"))
    assert len(attempts) == 1, attempts
    assert "refused, the list still reads" in attempts[0].read_text(encoding="utf-8")


@pytest.mark.parametrize("change, said", [
    ({"extra_type": "Late Fee"}, "of a type 'Late Fee' this app does not know"),
    ({"activity_extra": "<div>$100.00</div><div>Page 1 of 3</div>"}, "shows a pager"),
    ({"activity_extra": "<span>$100.00</span><span>Page 1 of 3</span>"}, "shows a pager"),
    ({"activity_extra": '<div class="pagination"><a href="#">Next \u203a</a></div>'}, "shows a pager"),
    ({"activity_extra": '<div class="dt-paging"><button class="dt-paging-button">2</button></div>'},
     "shows a pager"),
    ({"activity_extra": "<button>Load more</button>"}, "shows a pager"),
    ({"activity_extra": "<div>Showing 1 to 4 of 4 entries (filtered from 6 total entries)</div>"},
     "shows a filtered view"),
    ({"activity_extra": '<label for="loc">Service location</label>'
                        '<select id="loc"><option>One</option><option>Two</option></select>'},
     "choice of accounts or service locations"),
    ({"activity_extra": "<table><thead><tr><th>Transaction Date</th><th>Transaction Type</th></tr></thead>"
                        "<tbody><tr><td>05/31/2026</td><td>Billing</td></tr></tbody></table>"},
     "more than one transaction table"),
    ({"activity_extra": "<script>setTimeout(() => document.querySelector('tbody').insertAdjacentHTML("
                        "'beforeend', '<tr><td>06/30/2026</td><td>Late Fee</td><td></td><td>$1</td>"
                        "<td>$1</td></tr>'), 600)</script>"},
     "of a type 'Late Fee' this app does not know"),
    ({"pager": '<ul class="pagination"><li><a href="?page=2">2</a></li><li><a href="?page=2">Next</a></li></ul>'},
     "shows a pager"),
    ({"filter": '<label for="from">From</label><input type="date" id="from" name="StartDate">'},
     "shows a date filter"),
])
def test_anything_saying_activity_is_not_whole_stops_discover(attached, server, tmp_path, capsys,
                                                              change, said):
    for k, v in change.items():
        setattr(SITE, k, v)
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--discover")

    assert ended == ("exit", 1), folded(out)
    assert said in folded(out), folded(out)


@pytest.mark.parametrize("change", [
    {"extra_type": "Late Fee"},
    {"activity_extra": "<button>Load more</button>"},
    {"activity_extra": "<div>Showing 1 to 4 of 4 entries (filtered from 6 total entries)</div>"},
])
def test_a_list_that_stops_during_resume_stops_once(attached, server, tmp_path, capsys, change):
    """Discover read Activity whole. Resume reads no list of its own, so the
    first bill reads it, and when it stops the run stops there. Each bill
    used to go to Manual Review in turn, and the run ended looking finished.
    A second Resume would read the same list and stop at the same bill
    (#124), so the list is noted as one that stopped and the run says to use
    a run that lists first."""
    their_tab(attached, server)
    ended, out = run(tmp_path, attached, capsys, "--discover")
    assert "Discovery complete" in out, folded(out)
    for k, v in change.items():
        setattr(SITE, k, v)
    SITE.seen.clear()

    ended, out = run(tmp_path, attached, capsys, "--resume")

    said = folded(out)
    assert "stopped while bills were being fetched" in said, said
    assert "marked for manual review" not in out, said
    assert asked(site.DOCUMENTS_PATH) == 1, SITE.seen
    assert saved(tmp_path) == []
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is False
    assert "the list first" in said, said


def test_a_bill_activity_no_longer_lists_is_no_longer_asked_for(attached, server, tmp_path, capsys):
    """The oldest bill was not saved, then Activity's rolling window moved
    on and no longer lists it. The next Run All asks nothing of it, fails
    nothing and writes no failure file, and its record says it is no longer
    listed. Once Activity lists it again it is fetched (#250)."""
    gone = BILLS[-1][2]
    SITE.other_date_for = gone
    their_tab(attached, server)
    ended, out = run(tmp_path, attached, capsys, "--discover")
    assert ended == ("returned", 0), folded(out)
    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")
    assert len(saved(tmp_path)) == 2, folded(out)
    failures = sorted((tmp_path / "out").rglob("failure-all-*.json"))
    assert len(failures) == 1, folded(out)

    SITE.other_date_for = ""
    SITE.dropped = {gone}
    SITE.seen.clear()
    their_tab(attached, server)
    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert ended == ("returned", 0), folded(out)
    assert len(saved(tmp_path)) == 2, folded(out)
    assert asked("/secure/MyBill/%s/Print" % gone) == 0, SITE.seen
    assert sorted((tmp_path / "out").rglob("failure-all-*.json")) == failures, folded(out)
    assert "no longer lists this bill" in folded(out), folded(out)
    progress = json.loads((tmp_path / "out" / "progress.json").read_text(encoding="utf-8"))
    assert progress["id:%s" % gone]["state"] == "No Longer Listed", progress

    SITE.dropped = set()
    their_tab(attached, server)
    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert ended == ("returned", 0), folded(out)
    assert len(saved(tmp_path)) == 3, folded(out)
    assert asked("/secure/MyBill/%s/Print" % gone) == 1, SITE.seen
    progress = json.loads((tmp_path / "out" / "progress.json").read_text(encoding="utf-8"))
    assert progress["id:%s" % gone]["state"] == "Completed", progress


def test_a_screen_stylesheet_never_shapes_the_printed_bill(attached, server, tmp_path, capsys, drawn):
    """A stylesheet linked for the screen keeps its media when written in,
    so the printed bill is whole."""
    SITE.extra_links = '<link rel="stylesheet" media="screen" href="/css/screen.css">'
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    pdfs = saved(tmp_path)
    assert len(pdfs) == 3, folded(out)
    for html in drawn:
        assert '<style media="screen">' in html, html[:600]
    for pdf in pdfs:
        assert "TOTAL AMOUNT DUE" in text_of(pdf), text_of(pdf)


def test_a_letter_spaced_billing_date_is_still_the_bill(attached, server, tmp_path, capsys):
    """A print stylesheet that draws the labels in capitals, letter-spaced.
    Every bill is saved and reads as the bill (#250)."""
    SITE.extra_links = '<link rel="stylesheet" media="print" href="/css/spaced.css">'
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    pdfs = saved(tmp_path)
    assert len(pdfs) == len(BILLS), folded(out)
    for pdf in pdfs:
        text = text_of(pdf)
        assert site.is_drawn_bill(text), text
        assert site.drawn_billing_date(text), text
    assert not list((tmp_path / "out").rglob("*.drawing"))


def test_a_pdf_that_does_not_read_as_the_bill_is_not_kept(attached, server, tmp_path, capsys):
    """A stylesheet for print that hides the bill's lines: the page read as
    a bill, the PDF drawn from it does not, and nothing is kept."""
    SITE.extra_links = '<link rel="stylesheet" media="print" href="/css/print.css">'
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert saved(tmp_path) == [], folded(out)
    assert out.count("Nothing was saved, and the next run tries it again") == len(BILLS), folded(out)
    assert not list((tmp_path / "out").rglob("*.drawing"))


def test_a_stylesheet_that_stalls_is_given_up_on_and_fails_the_bill(attached, server, tmp_path, capsys,
                                                                   monkeypatch, caplog):
    monkeypatch.setattr(site, "FETCH_MS", 1000)
    SITE.extra_links = '<link rel="stylesheet" href="/css/stall.css">'
    their_tab(attached, server)

    started = time.monotonic()
    with caplog.at_level("WARNING", logger="tualatin_docs.site"):
        ended, out = run(tmp_path, attached, capsys, "--all", "--yes")
    took = time.monotonic() - started

    assert saved(tmp_path) == [], folded(out)
    assert stylesheet_left_out(caplog) == 3, caplog.text[-2000:]
    assert asked("/img/logo.png") == 0, SITE.seen
    # Waited out, the three stalls alone would take 3 * STALL seconds.
    assert took < 2 * STALL, took


@pytest.mark.parametrize("how", ["stall", "silent"])
def test_after_the_first_image_that_stalls_nothing_more_is_asked_for(attached, server, tmp_path, capsys,
                                                                     monkeypatch, caplog, how):
    """Images are best effort. Six that stall, sending their headers and
    then nothing or nothing at all, leave a bill kept without them, and
    after the first runs out of time the rest are not asked for, so the
    limits never add up one after another."""
    monkeypatch.setattr(site, "FETCH_MS", 1000)
    SITE.extra_imgs = "".join('<img src="/img/%s%d.png">' % (how, n) for n in range(1, 7))
    their_tab(attached, server)

    with caplog.at_level("WARNING", logger="tualatin_docs.site"):
        ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert len(saved(tmp_path)) == 3, folded(out)
    assert sum("without 6 of its images" in r.getMessage() for r in caplog.records) == 3, caplog.text[-2000:]
    assert asked("/img/logo.png") == 3, SITE.seen
    assert asked("/img/%s1.png" % how) == 3, SITE.seen
    assert sum(asked("/img/%s%d.png" % (how, n)) for n in range(2, 7)) == 0, SITE.seen


def test_nothing_more_is_asked_for_after_the_first_that_does_not_fit(attached, server, tmp_path,
                                                                    capsys, monkeypatch, drawn):
    """Stylesheets with no Content-Length, each read only as far as what is
    left of the budget, and after the first nothing more is asked for. A
    stylesheet first spends all but about 90 KB of a 3 MB budget, so the
    one huge sheet asked for is read no further than that and not to the
    3 MB the bounded reader alone would allow. The server gets well under
    3 MB of it out for each bill, so the reading itself stopped."""
    monkeypatch.setattr(site, "MAX_PAGE_BYTES", 3 * 1024 * 1024)
    SITE.fill = 3 * 1024 * 1024 - 100_000
    SITE.extra_links = '<link rel="stylesheet" href="/css/fill.css">' + "".join(
        '<link rel="stylesheet" href="/css/huge%d.css">' % n for n in (1, 2, 3))
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert saved(tmp_path) == [] and drawn == [], folded(out)
    assert asked("/css/huge1.css") == 3, SITE.seen
    assert asked("/css/huge2.css") == 0 and asked("/css/huge3.css") == 0, SITE.seen
    assert asked("/img/logo.png") == 0, SITE.seen
    assert SITE.sent["/css/huge1.css"] < 3 * 1024 * 1024, SITE.sent


def test_a_stylesheet_the_browser_does_not_apply_is_not_written_in(attached, server, tmp_path, capsys,
                                                                    drawn):
    """An alternate stylesheet, or one marked disabled, that would hide
    the bill's lines. Neither is asked for, and the bill is whole."""
    SITE.extra_links = ('<link rel="alternate stylesheet" href="/css/print.css" title="Short">'
                        '<link rel="stylesheet" href="/css/print.css" disabled>')
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert len(saved(tmp_path)) == 3, folded(out)
    assert asked("/css/print.css") == 0, SITE.seen
    for html in drawn:
        assert "overflow: hidden" not in html


def test_a_page_written_out_larger_than_the_limit_is_not_drawn(attached, server, tmp_path, capsys,
                                                              monkeypatch, caplog, drawn):
    """Read, it fits. Written out again, each "&" is "&amp;"."""
    monkeypatch.setattr(site, "MAX_PAGE_BYTES", 60_000)
    SITE.amp = 20_000
    their_tab(attached, server)

    with caplog.at_level("WARNING", logger="tualatin_docs.site"):
        ended, out = run(tmp_path, attached, capsys, "--all", "--yes")

    assert drawn == [] and saved(tmp_path) == [], folded(out)
    assert "written out is larger" in caplog.text, caplog.text[-2000:]


def test_login_says_why_an_activity_it_read_was_not_whole(attached, server, tmp_path, capsys):
    SITE.extra_type = "Late Fee"
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--login")

    assert "Activity opened, but its table was not read whole" in folded(out), folded(out)
    assert "of a type 'Late Fee'" in folded(out), folded(out)
    assert "cannot say whether" not in out
    assert ended == ("exit", 1), folded(out)


def test_login_says_why_when_activity_was_still_drawing_rows(attached, server, tmp_path, capsys,
                                                             monkeypatch):
    """A stop inside the opening of Activity, its rows still arriving, is
    said as such and not as a sign-in Login cannot tell."""
    monkeypatch.setattr(site, "SETTLE_MS", 200)
    monkeypatch.setattr(site, "SETTLE_ROUNDS", 3)
    SITE.activity_extra = ("<script>setInterval(() => document.querySelector('tbody').insertAdjacentHTML("
                           "'beforeend', '<tr><td>06/30/2026</td><td>Payment</td><td></td><td>$1</td>"
                           "<td>$1</td></tr>'), 50)</script>")
    their_tab(attached, server)

    ended, out = run(tmp_path, attached, capsys, "--login")

    assert "since the Activity table was still drawing rows" in folded(out), folded(out)
    assert "cannot say whether" not in out
    assert ended == ("exit", 1), folded(out)

