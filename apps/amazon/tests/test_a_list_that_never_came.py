"""--login, and the discovery a run starts with, against made-up Amazon
pages in a real browser.

Walmart's --login said Success while its own log said the purchase history
never appeared. The tab was still on the history with nothing on it, while
a bot check decided, and a moment later it was the check itself. This app
asked the same way, one look at a page its list never came to, so here the
list never comes, or the page turns into Amazon's own check the moment
after the app first looks at it. Neither may be called a success, and
discovery may not read either one as a year with no orders.

A year with no orders is real, and discovery meets one at the end of every
unscoped run. Amazon's page for it has no order cards and says "0 orders",
which is what tells it apart from a page that never drew its list.

The browser for the attached runs is started here as a program of its own
with a debugging port, the way login.bat leaves one open, and the app
attaches to it over CDP exactly as it does at home. Every page comes from a
server on this machine and the browser resolves no host name, so nothing
reaches Amazon. Every order number and amount is invented.
"""
import json
import subprocess
import sys
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import amazon_receipts as app_mod
import amazon_site as site
from paperpull_core import browser as browser_launcher
from paperpull_core import testkit

THIS_YEAR = date.today().year
LAST_YEAR = THIS_YEAR - 1
FIRST_ORDER = "111-0000000-0000001"
SECOND_ORDER = "111-0000000-0000002"
HISTORY = "/gp/css/order-history"

# Every host name fails to resolve, and only this machine's own address is
# left alone, so a page the test forgot to point here goes nowhere.
NO_HOSTS = "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1"

# The history while a bot check decides. Nothing on it but the check's own
# script, which asks the server what it decided.
DECIDING = """<!doctype html><html><head><title>Amazon.com</title></head><body>
<div id="a-page"></div>
<script>
(function wait() {
  fetch('/decision', {cache: 'no-store'}).then(r => r.text()).then(t => {
    if (t === 'decided') location.replace('/errors/validateCaptcha');
    else setTimeout(wait, 150);
  }, () => setTimeout(wait, 150));
})();
</script></body></html>"""

# Amazon's own check, in its own words.
CHECK = """<!doctype html><html><head><title>Amazon.com</title></head><body>
<h4>Enter the characters you see below</h4>
<p>Sorry, we just need to make sure you're not a robot. For best results,
please make sure your browser is accepting cookies.</p>
<form action="/errors/validateCaptcha"><input id="captchacharacters"></form>
</body></html>"""

CARD = """<div class="order-card js-order-card">
<div>Order placed</div><div>January 2, %d</div>
<div>Total</div><div>$%s</div>
<div>Order # %s</div>
<a href="/gp/your-account/order-details?orderID=%s">View order details</a>
</div>"""


def orders_page(count: int, cards: str = "") -> str:
    """The Your Orders page as Amazon draws it, its own count in the period
    menu's label and the orders under it."""
    return """<!doctype html><html><head><title>Your Orders</title></head><body>
<section class="your-orders-content-container js-yo-container">
<h1>Your Orders</h1>
<form class="js-time-filter-form" action="/your-orders/orders">
<label class="a-form-label time-filter__label" for="time-filter">
<span class="num-orders">%d orders</span> placed in</label>
<select id="time-filter" name="timeFilter"><option>past 3 months</option></select>
</form>
%s
</section></body></html>""" % (count, cards)


LISTED = orders_page(2, CARD % (THIS_YEAR, "23.41", FIRST_ORDER, FIRST_ORDER)
                     + CARD % (THIS_YEAR, "58.20", SECOND_ORDER, SECOND_ORDER))
EMPTY = orders_page(0)

# The list a tester's amazon.de drew (#207). No card class the app knows, no
# order number in the text, no orderID= link. Each order's header holds the
# ship-to name and the invoice menu (Rechnung), both Amazon popover triggers
# of the same shape, and only the invoice menu's data names the order. The
# page tells the server of any press, key or focus, and pressing either
# trigger fetches its popover, so a press shows in SITE.seen as well.
WATCHED = """<script>
['click','dblclick','auxclick','mousedown','mouseup','pointerdown','pointerup',
 'keydown','keyup','input','change','submit','touchstart','focusin'].forEach(t =>
  document.addEventListener(t, () => fetch('/event?type=' + t), true));
document.addEventListener('click', e => {
  const s = e.target.closest('[data-a-popover]');
  if (s) fetch(JSON.parse(s.getAttribute('data-a-popover')).url || '/your-orders/address/popover');
}, true);
</script>"""

NEW_CARD = """<div class="x1" data-a="1" data-b="2" data-c="3" data-d="4"><div class="h">
<div><div>Bestellung aufgegeben</div><div>%(day)s. Januar %(year)d</div></div>
<div><div>Summe</div><div>%(total)s €</div></div>
<ul><li>
<span data-action="a-popover" data-a-popover='{"url":"/your-orders/address/popover?addressId=X1","position":"triggerBottom"}'><a href="javascript:void(0)">Dana Example<i></i></a></span>
%(menu)s
</li></ul></div>
<div><a href="/dp/B000000001">Invented Product</a></div></div>"""

INVOICE_MENU = ("""<span data-action="a-popover" data-a-popover='{"url":"/your-orders/invoice/"""
                """popover?orderId=%s","position":"triggerBottom"}'><a href="javascript:void(0)">"""
                """Rechnung<i></i></a></span>""")


def new_layout(count: int, orders) -> str:
    """The tester's list, `orders` as (order id, day, total), or with no
    invoice menu where the id is None."""
    cards = "".join(NEW_CARD % {"day": day, "year": THIS_YEAR, "total": total,
                                "menu": INVOICE_MENU % oid if oid else ""}
                    for oid, day, total in orders)
    return """<!doctype html><html><head><title>Meine Bestellungen</title></head><body>
<section><form action="/your-orders/orders"><label class="time-filter__label" for="t">
<b>%d Bestellungen</b> aufgegeben in</label><select id="t"><option>%d</option></select></form>
%s</section>%s</body></html>""" % (count, THIS_YEAR, cards, WATCHED)


NEW_LISTED = new_layout(2, [(FIRST_ORDER, 2, "23,41"), (SECOND_ORDER, 5, "58,20")])
# The page as the tester's failure files count it, the count and the
# products, and nothing on it naming an order.
NEW_UNNAMED = new_layout(16, [(None, 2, "23,41"), (None, 5, "58,20")])

HOME = """<!doctype html><html><head><title>Amazon.com</title></head>
<body><h1>Amazon.com</h1></body></html>"""


class FakeAmazon:
    """What the made-up site shows, set by each test. The order history with
    no year is what --login opens, and each year's page is what discovery
    opens, one at a time."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.front = DECIDING
        self.years = {}
        self.other_years = DECIDING
        # A year whose list runs over several pages, by year, each page as
        # Amazon draws it, chosen by the startIndex it is asked for.
        self.paged = {}
        self.decided = threading.Event()
        self.seen = []

    def history(self, query: dict) -> str:
        spec = (query.get("timeFilter") or [""])[0]
        if not spec.startswith("year-"):
            return self.front
        year = int(spec[5:])
        if year in self.paged:
            pages = self.paged[year]
            at = int((query.get("startIndex") or ["0"])[0]) // 10
            # Past the end, Amazon keeps serving the last page.
            return pages[min(at, len(pages) - 1)]
        return self.years.get(year, self.other_years)


SITE = FakeAmazon()


def orders_this_year_and_none_before():
    SITE.front = LISTED
    SITE.years = {THIS_YEAR: LISTED}
    SITE.other_years = EMPTY


class _Handler(BaseHTTPRequestHandler):
    # Keep-alive, one connection reused rather than one per request, as in
    # core/tests/test_ready_live.py. Every answer carries its length.
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        parts = urlsplit(self.path)
        SITE.seen.append(parts.path + ("?" + parts.query if parts.query else ""))
        if parts.path == HISTORY:
            body, kind = SITE.history(parse_qs(parts.query)), "text/html; charset=utf-8"
        elif parts.path == "/errors/validateCaptcha":
            body, kind = CHECK, "text/html; charset=utf-8"
        elif parts.path == "/":
            body, kind = HOME, "text/html; charset=utf-8"
        elif parts.path == "/decision":
            body, kind = ("decided" if SITE.decided.is_set() else "wait"), "text/plain"
        elif parts.path == "/event" or parts.path.startswith("/your-orders/"):
            body, kind = "", "text/plain"
        else:
            self.send_error(404)
            return
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d" % httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture(scope="module")
def browser_exe():
    """Playwright's own Chromium, found the way the app finds it in its
    bundled mode, so it is never the person's everyday browser."""
    pytest.importorskip("playwright.sync_api")
    found = browser_launcher.browser_candidates(mode=browser_launcher.BUNDLED)
    if not found:
        pytest.skip("no browser to drive")
    return found[0][1]


@pytest.fixture(scope="module")
def attached(browser_exe, tmp_path_factory):
    """A browser started as a program of its own with a debugging port,
    which is what the app attaches to at home. Its address, for cdp_url.
    testkit.drawn_browser hands it over only once a tab opened the way the
    app opens one has drawn a page, since a browser that has only just
    started can abort its first navigation, which is how the GitHub and
    Walmart copies of this test failed on CI."""
    try:
        with testkit.drawn_browser(browser_exe, lambda: tmp_path_factory.mktemp("attached-profile"),
                                   args=(NO_HOSTS,)) as url:
            yield url
    except testkit.NoDebugPort:
        pytest.skip("the browser opened no debugging port")


@pytest.fixture(autouse=True)
def fake_amazon(server, monkeypatch):
    """Every address the app opens points at the made-up site, and every
    wait is short, the list's thirty seconds included."""
    SITE.reset()
    # Login's redirect guard asks this of every address the tab is sent to.
    # The made-up site is let through beside the provider's own hosts, and
    # anywhere else is still refused.
    own_hosts = site.is_safe_url
    monkeypatch.setattr(site, "is_safe_url", lambda url: (
        (url or "").startswith(server + "/") or own_hosts(url)))
    real = site.set_marketplace

    def here(domain=None):
        # The app chooses its store as it starts, and every address it
        # builds after that starts from BASE, so BASE is moved after it.
        said = real(domain)
        monkeypatch.setattr(site, "BASE", server)
        monkeypatch.setitem(site.URLS, "home", server + "/")
        monkeypatch.setitem(site.URLS, "orders", server + HISTORY)
        return said

    monkeypatch.setattr(site, "set_marketplace", here)
    monkeypatch.setattr(site, "ORDERS_WAIT_MS", 800, raising=False)
    monkeypatch.setattr(site, "YEAR_WAIT_MS", 800, raising=False)
    monkeypatch.setattr(site, "SETTLE_MS", 0, raising=False)
    monkeypatch.setattr(site, "YEAR_SETTLE_MS", 0, raising=False)
    monkeypatch.setattr(site, "CHALLENGE_WAIT_MS", 1500, raising=False)
    monkeypatch.setattr(site, "EMPTY_RECHECK_MS", 1500, raising=False)
    return SITE


@pytest.fixture()
def decides_after_the_first_look(monkeypatch):
    """The page turns into the check the moment after the app first looks
    at the blank history, which is when Walmart's moved in the report. Tied
    to the app's look rather than to a clock, so it happens after that look
    however long the app waited for the list."""
    real = site.detect_security_challenge

    def look(page):
        said = real(page)
        SITE.decided.set()
        return said

    monkeypatch.setattr(site, "detect_security_challenge", look)
    # Long enough for the move to arrive. It stops looking when it does.
    monkeypatch.setattr(site, "CHALLENGE_WAIT_MS", 5000, raising=False)


@pytest.fixture(params=["attached", "launched here"])
def mode(request, monkeypatch):
    """How the app has its browser. Attached is login.bat's window over
    CDP. Launched here is the older setting with no cdp_url, where the app
    starts its own and waits for Enter, forced headless for the test."""
    if request.param == "attached":
        return request.param, request.getfixturevalue("attached")
    pw = pytest.importorskip("playwright.sync_api")
    real = pw.BrowserType.launch_persistent_context

    def headless(self, user_data_dir, **kw):
        kw["headless"] = True
        kw["args"] = list(kw.get("args") or []) + [NO_HOSTS]
        return real(self, user_data_dir, **kw)

    monkeypatch.setattr(pw.BrowserType, "launch_persistent_context", headless)
    # The person pressed Enter after signing in.
    monkeypatch.setattr(browser_launcher, "pause_for_sign_in", lambda *a, **k: True)
    return request.param, ""


def config_for(tmp_path, cdp_url):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "launched-profile"), "cdp_url": cdp_url,
        "delay_min_seconds": 0, "delay_max_seconds": 0}), encoding="utf-8")
    return cfg


def printed(capsys):
    """What the app printed, with its line breaks read as spaces, since a
    message is wrapped wherever it happens to fill a line."""
    return " ".join(capsys.readouterr().out.split())


def login(tmp_path, cdp_url, capsys):
    assert app_mod.main(["--login", "--config", str(config_for(tmp_path, cdp_url))]) == 0
    return printed(capsys)


def claims_a_session(out):
    return "Success" in out or "Signed-in session detected" in out


# -- --login ----------------------------------------------------------------------

def test_an_order_list_that_never_comes_is_not_called_a_success(mode, tmp_path, capsys):
    how, cdp_url = mode
    out = login(tmp_path, cdp_url, capsys)

    assert not claims_a_session(out), out
    assert "orders did not load" in out and "Look at the browser window" in out, out


def test_a_page_that_turns_into_the_check_is_reported(mode, decides_after_the_first_look,
                                                      tmp_path, capsys):
    how, cdp_url = mode
    out = login(tmp_path, cdp_url, capsys)

    assert not claims_a_session(out), out
    assert "Security challenge detected: 'enter the characters you see'" in out, out
    assert "/errors/validateCaptcha" in SITE.seen, "the page really did turn into the check"


def test_an_order_list_that_comes_is_still_a_success(mode, tmp_path, capsys):
    """What worked before still works. The list is there, so it says so."""
    orders_this_year_and_none_before()
    how, cdp_url = mode
    out = login(tmp_path, cdp_url, capsys)

    said = ("Success: connected to your signed-in Amazon session." if how == "attached"
            else "Signed-in session detected.")
    assert said in out, out
    assert "did not load" not in out


def test_a_period_with_no_orders_is_still_a_signed_in_list(mode, tmp_path, capsys):
    """Nobody has ordered in the last three months, which is what the order
    history opens on. Amazon says "0 orders", and that is its list."""
    SITE.front = EMPTY
    how, cdp_url = mode
    out = login(tmp_path, cdp_url, capsys)

    assert claims_a_session(out), out
    assert "did not load" not in out


# -- discovery ----------------------------------------------------------------------

def stopped_run(tmp_path, cdp_url, capsys, *flags):
    """The run, which has to stop rather than finish. Leaving on SystemExit
    with the exception in flight is what the core reports to the panel as
    stopped, rather than as a clean finish, and core/tests/test_run_reporting.py
    holds every app's main to that."""
    cfg = config_for(tmp_path, cdp_url)
    with pytest.raises(SystemExit) as stopped:
        app_mod.main([*flags, "--config", str(cfg)])
    out = printed(capsys)
    assert stopped.value.code == 0, out
    return out


def known(tmp_path):
    path = tmp_path / "out" / "discovery.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def test_a_pilot_stops_rather_than_find_nothing_on_a_list_that_never_comes(attached, tmp_path,
                                                                           capsys):
    """It used to find no orders on the blank page, take the year as empty
    and go on, and with nothing to do the run finished, and the panel read
    it as clean."""
    out = stopped_run(tmp_path, attached, capsys, "--pilot", "--year", str(THIS_YEAR))

    assert "orders did not load" in out and "run this again" in out, out
    assert not known(tmp_path), "nothing is recorded from a page with no list on it"
    assert list((tmp_path / "out" / "Diagnostics").glob("failure-*.json")), \
        "the page as it was is kept for whoever repairs this"


def test_a_pilot_stops_on_the_check_that_arrives_a_moment_later(attached,
                                                                decides_after_the_first_look,
                                                                tmp_path, capsys):
    """One year. A walk over several met the check when it looked again at
    the next year's page, so it did stop, one year too late. A walk over
    one never looked again, and finished as though there were none."""
    out = stopped_run(tmp_path, attached, capsys, "--pilot", "--year", str(THIS_YEAR))

    assert "Security challenge detected: 'enter the characters you see'" in out, out
    assert "I will NOT attempt to bypass it" in out
    assert "/errors/validateCaptcha" in SITE.seen
    assert not known(tmp_path)


def test_a_year_that_never_comes_is_not_where_the_history_ends(attached, tmp_path, capsys):
    """This year's orders come and last year's page never draws. The walk
    used to take last year as empty, which is where an Amazon history
    starts, so it stopped there and finished clean with every order before
    it missed."""
    SITE.years = {THIS_YEAR: LISTED}
    SITE.other_years = DECIDING
    out = stopped_run(tmp_path, attached, capsys, "--discover",
                      "--start-date", "%d-01-01" % LAST_YEAR)

    assert "orders did not load" in out, out
    assert sorted(known(tmp_path)) == ["Online:" + FIRST_ORDER, "Online:" + SECOND_ORDER], \
        "what was read before the page that never came is kept"


def test_discovery_still_reads_a_list_that_comes(attached, tmp_path, capsys):
    """What worked before still works. This year's orders are read, and last
    year's "0 orders" is where the history starts, so the walk ends there."""
    orders_this_year_and_none_before()
    cfg = config_for(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0

    records = known(tmp_path)
    assert sorted(records) == ["Online:" + FIRST_ORDER, "Online:" + SECOND_ORDER], records
    assert records["Online:" + FIRST_ORDER]["purchase_date"] == "%d-01-02" % THIS_YEAR
    assert "did not load" not in printed(capsys)
    assert HISTORY + "?timeFilter=year-%d" % LAST_YEAR in SITE.seen


def test_years_with_no_orders_are_read_as_empty_not_as_failed(attached, tmp_path, capsys):
    """Every year in scope says "0 orders". That is an account with nothing
    there to find, and the run finishes rather than stopping."""
    SITE.front = SITE.other_years = EMPTY
    cfg = config_for(tmp_path, attached)
    assert app_mod.main(["--discover", "--start-date", "%d-01-01" % LAST_YEAR,
                         "--config", str(cfg)]) == 0

    out = printed(capsys)
    assert "Discovery complete" in out and "did not load" not in out, out
    assert not known(tmp_path)


def answering(monkeypatch, then=None, limit=5):
    """Somebody at the console, who presses Enter at every question. Past
    `limit` questions they give up with Ctrl+C, so a loop that asks forever
    fails here rather than hanging the suite."""
    asked = []

    def answer(prompt):
        asked.append(prompt)
        if len(asked) > limit:
            raise KeyboardInterrupt
        if then:
            then()
        return ""

    monkeypatch.setattr(browser_launcher, "ask_or_none", answer)
    return asked


def test_with_somebody_there_it_asks_them_to_look_and_then_goes_on(attached, tmp_path,
                                                                   capsys, monkeypatch):
    """At a console the run waits for the person rather than stopping, and
    once they say the page shows their orders it opens the year again."""
    asked = answering(monkeypatch, then=orders_this_year_and_none_before)
    cfg = config_for(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0

    assert len(asked) == 1 and "shows your orders" in asked[0], asked
    assert sorted(known(tmp_path)) == ["Online:" + FIRST_ORDER, "Online:" + SECOND_ORDER]


# -- a year of many orders -------------------------------------------------------------

NEXT = """<ul class="a-pagination"><li class="a-last"><a href="%s">Next</a></li></ul>"""


def a_long_year(year: int, pages: int, dated=lambda p: "January 2"):
    """This year's order list, ten orders a page over `pages` pages, each
    page but the last with Amazon's Next under it, and no year before it.
    Order numbers are invented, one per order, in the order they are listed.
    `dated` gives the day each page's orders were placed, by page."""
    total = pages * 10
    drawn = []
    for p in range(pages):
        card = CARD.replace("January 2", dated(p))
        cards = "".join(card % (year, "12.34", oid, oid) for oid in (
            "111-0000000-%07d" % n for n in range(p * 10 + 1, p * 10 + 11)))
        if p < pages - 1:
            cards += NEXT % (HISTORY + "?timeFilter=year-%d&startIndex=%d" % (year, (p + 1) * 10))
        drawn.append(orders_page(total, cards))
    SITE.front = drawn[0]
    SITE.paged = {year: drawn}
    SITE.other_years = EMPTY
    return total


def listing_note(tmp_path):
    return json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))


def test_a_year_of_more_than_six_hundred_orders_is_read_to_its_end(attached, tmp_path, capsys):
    """A year's list was read sixty pages at most, six hundred orders, and
    then left with no word, and the list was noted as read whole. A year past
    that had its later orders never found, and the run finished clean. Here
    the year has sixty one pages, and every order on them is found."""
    total = a_long_year(THIS_YEAR, 61)
    cfg = config_for(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0

    assert len(known(tmp_path)) == total, printed(capsys)
    assert "Online:111-0000000-%07d" % total in known(tmp_path), "the last page's orders are found"
    assert listing_note(tmp_path)["complete"] is True


def test_a_year_that_runs_past_the_page_limit_stops_the_run(attached, tmp_path, capsys,
                                                            monkeypatch):
    """Past the limit the year still shows a next page, so the list is not
    whole. The run keeps what it read and stops rather than finish clean, with
    the page as it was kept for whoever repairs this, and the list noted as
    one that stopped, so a Resume reads it again first."""
    monkeypatch.setattr(app_mod, "YEAR_PAGES", 3)
    a_long_year(THIS_YEAR, 4)
    out = stopped_run(tmp_path, attached, capsys, "--discover")

    assert "ran past 3 pages" in out and "stops at the same place" in out, out
    assert len(known(tmp_path)) == 30, "what was read before the limit is kept"
    assert listing_note(tmp_path)["complete"] is False
    assert list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    # A page that was not what it expected. After Check what's there the
    # panel answers it with Check again and a support report, not a sign-in,
    # and the app's own words say running it again stops at the same place.
    assert '"stopped": 1' in out and '"stop": "page"' in out, out


def test_a_start_date_whose_orders_all_came_before_the_limit_is_not_a_stop(attached, tmp_path,
                                                                           capsys, monkeypatch):
    """The list runs newest first. With a start date, a last page whose
    orders are all older than it says every order in scope was read, so the
    run goes on as it always did, whatever pages come after."""
    monkeypatch.setattr(app_mod, "YEAR_PAGES", 3)
    a_long_year(THIS_YEAR, 4, dated=lambda p: "June 3" if p == 0 else "January 2")
    cfg = config_for(tmp_path, attached)
    assert app_mod.main(["--discover", "--start-date", "%d-03-01" % THIS_YEAR,
                         "--config", str(cfg)]) == 0

    out = printed(capsys)
    assert len(known(tmp_path)) == 10 and "ran past" not in out, out


def test_a_start_date_with_orders_in_scope_at_the_limit_still_stops(attached, tmp_path, capsys,
                                                                    monkeypatch):
    """A start date does not excuse a last page that still holds orders it
    asks for, since the pages after it may hold more."""
    monkeypatch.setattr(app_mod, "YEAR_PAGES", 3)
    a_long_year(THIS_YEAR, 4, dated=lambda p: "June 3" if p < 3 else "January 2")
    out = stopped_run(tmp_path, attached, capsys, "--discover",
                      "--start-date", "%d-03-01" % THIS_YEAR)

    assert "ran past 3 pages" in out, out
    assert len(known(tmp_path)) == 30


# A start date in the year ends that year's paging once a page is past it (#497).

def dates_by_page(*days):
    return lambda p: days[p]


def pages_asked():
    """The pages of this year's list the run opened, by startIndex."""
    asked = [parse_qs(urlsplit(s).query) for s in SITE.seen if s.startswith(HISTORY)]
    return [int((q.get("startIndex") or ["0"])[0]) for q in asked
            if q.get("timeFilter") == ["year-%d" % THIS_YEAR]]


def redate_one(page, day, to):
    """One order of that page of this year's list gets another date, or
    with `to` empty none the app can read."""
    placed = "%s, %d" % (day, THIS_YEAR)
    drawn = SITE.paged[THIS_YEAR]
    assert drawn[page].count(placed) == 10
    drawn[page] = drawn[page].replace(placed, "%s, %d" % (to, THIS_YEAR) if to else "", 1)


def discover_from(tmp_path, cdp_url, *flags, **settings):
    cfg = config_for(tmp_path, cdp_url)
    if settings:
        cfg.write_text(json.dumps({**json.loads(cfg.read_text(encoding="utf-8")), **settings}),
                       encoding="utf-8")
    assert app_mod.main(["--discover", *flags, "--config", str(cfg)]) == 0


@pytest.mark.parametrize("configured", [False, True], ids=["--start-date", "default_start_date"])
def test_paging_stops_after_a_page_wholly_before_the_start_date(attached, tmp_path, capsys,
                                                                configured):
    """The first page is in scope, the second is all before the start date,
    and the third and fourth are never asked for. The list was not cut
    short, and what the run says and notes is what it always was."""
    a_long_year(THIS_YEAR, 4, dated=dates_by_page("June 3", "January 9", "January 5",
                                                  "January 2"))
    floor = "%d-03-01" % THIS_YEAR
    if configured:
        discover_from(tmp_path, attached, default_start_date=floor)
    else:
        discover_from(tmp_path, attached, "--start-date", floor)

    out = printed(capsys)
    assert pages_asked() == [0, 10], SITE.seen
    assert len(known(tmp_path)) == 10
    assert "Discovery complete. Purchases known: 10" in out, out
    assert "ran past" not in out and '"stopped": 0' in out, out
    assert not list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    # A run given its scope says nothing of the whole list. A start date in
    # the settings is the whole of what this install asks for.
    if configured:
        assert listing_note(tmp_path)["complete"] is True
    else:
        assert not (tmp_path / "out" / "last-listing.json").exists()


@pytest.mark.parametrize("before", [True, False], ids=["read whole", "stopped"])
def test_stopping_at_the_start_date_leaves_the_note_of_the_whole_list(attached, tmp_path,
                                                                      capsys, before):
    """A run that ends its paging at the start date read its own part of the
    history, so the note keeps what it said of the whole list."""
    a_long_year(THIS_YEAR, 3, dated=dates_by_page("June 3", "January 5", "January 2"))
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    (out_dir / "last-listing.json").write_text(json.dumps(
        {"complete": before, "at": "2026-01-01T00:00:00"}), encoding="utf-8")
    discover_from(tmp_path, attached, "--start-date", "%d-03-01" % THIS_YEAR)

    assert pages_asked() == [0, 10], SITE.seen
    assert listing_note(tmp_path)["complete"] is before, printed(capsys)


@pytest.mark.parametrize("to, found", [("June 1", 21), ("", 20)], ids=["in scope", "undated"])
def test_paging_goes_on_past_a_page_with_one_order_not_known_to_be_before(attached, tmp_path,
                                                                          capsys, to, found):
    """One order of the second page is in scope, or has no date the app can
    read, so the third page is asked for, and the orders on it are found."""
    a_long_year(THIS_YEAR, 3, dated=dates_by_page("June 3", "January 5", "June 2"))
    redate_one(1, "January 5", to)
    discover_from(tmp_path, attached, "--start-date", "%d-03-01" % THIS_YEAR)

    in_scope = [r for r in known(tmp_path).values() if r["purchase_date"]]
    assert pages_asked() == [0, 10, 20], SITE.seen
    assert len(in_scope) == found, printed(capsys)
    assert len(known(tmp_path)) == 21, "an order with no date is kept, as it always was"


def test_an_end_date_alone_never_ends_the_paging(attached, tmp_path, capsys):
    """The newest orders come first, so pages past the end date say nothing
    of the ones after them, and the year is read to its end."""
    a_long_year(THIS_YEAR, 3, dated=dates_by_page("June 3", "June 2", "January 2"))
    discover_from(tmp_path, attached, "--end-date", "%d-03-01" % THIS_YEAR)

    assert pages_asked() == [0, 10, 20], SITE.seen
    assert len(known(tmp_path)) == 30, printed(capsys)


def test_a_year_that_ends_on_the_last_page_the_limit_allows_is_whole(attached, tmp_path,
                                                                     capsys, monkeypatch):
    """A year whose last page is the last one the limit reads has no next
    page under it, so it ended, and the run finishes as it always did."""
    monkeypatch.setattr(app_mod, "YEAR_PAGES", 3)
    total = a_long_year(THIS_YEAR, 3)
    cfg = config_for(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0

    out = printed(capsys)
    assert len(known(tmp_path)) == total and "ran past" not in out, out
    assert listing_note(tmp_path)["complete"] is True


# -- an order list drawn without cards (#207) -----------------------------------------

def de_config(tmp_path, cdp_url):
    cfg = config_for(tmp_path, cdp_url)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["marketplace"] = "amazon.de"
    cfg.write_text(json.dumps(data), encoding="utf-8")
    return cfg


def touched():
    """What the page reported pressed, typed or focused, and any popover a
    press fetched."""
    return [s for s in SITE.seen if s.startswith(("/event", "/your-orders/"))]


def test_discovery_reads_the_testers_list_from_its_invoice_menus(attached, tmp_path, capsys):
    """The tester's list, which stopped Discover at "did not appear", is
    read, each order with its own date and total, and nothing on the page is
    pressed, typed into or focused."""
    SITE.years = {THIS_YEAR: NEW_LISTED}
    SITE.other_years = new_layout(0, [])
    cfg = de_config(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0

    out = printed(capsys)
    records = known(tmp_path)
    assert sorted(records) == ["Online:" + FIRST_ORDER, "Online:" + SECOND_ORDER], (records, out)
    first = records["Online:" + FIRST_ORDER]
    second = records["Online:" + SECOND_ORDER]
    assert first["purchase_date"] == "%d-01-02" % THIS_YEAR and "23.41" in first["total"]
    assert second["purchase_date"] == "%d-01-05" % THIS_YEAR and "58.20" in second["total"]
    assert "did not load" not in out
    assert touched() == [], touched()


def test_login_takes_the_testers_list_as_a_signed_in_list(attached, tmp_path, capsys):
    SITE.front = NEW_LISTED
    cfg = de_config(tmp_path, attached)
    assert app_mod.main(["--login", "--config", str(cfg)]) == 0
    out = printed(capsys)
    assert claims_a_session(out), out
    assert touched() == []


def test_the_testers_page_with_nothing_naming_an_order_still_did_not_appear(attached, tmp_path,
                                                                            capsys):
    """Ship-to names, products and a count of sixteen, and no invoice menu.
    No order is made up from it, and the run stops as before."""
    SITE.years = {THIS_YEAR: NEW_UNNAMED}
    SITE.other_years = NEW_UNNAMED
    out = stopped_run(tmp_path, attached, capsys, "--pilot", "--year", str(THIS_YEAR))

    assert "orders did not load" in out, out
    assert not known(tmp_path)
    assert touched() == []


def test_the_page_does_tell_of_a_press(attached, server):
    """The control for the three above. A press of the ship-to name is seen
    by the page and fetches the ship-to card, so an empty touched() means
    nothing was pressed, not that nothing could be seen."""
    sync = pytest.importorskip("playwright.sync_api")
    SITE.years = {THIS_YEAR: NEW_LISTED}
    with sync.sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(attached)
        page = browser.contexts[0].new_page()
        try:
            page.goto(server + HISTORY + "?timeFilter=year-%d" % THIS_YEAR)
            page.get_by_text("Dana Example").first.click()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not any(
                    s.startswith("/your-orders/address/popover") for s in SITE.seen):
                page.wait_for_timeout(100)
        finally:
            page.close()
    assert "/event?type=click" in SITE.seen
    assert any(s.startswith("/your-orders/address/popover") for s in SITE.seen)


def test_a_list_that_showed_fewer_orders_than_its_count_stops_after_what_it_read(attached,
                                                                                 tmp_path, capsys):
    """Three orders counted, two named. The two are kept, and the run says so
    and stops rather than take the year as read whole."""
    SITE.years = {THIS_YEAR: new_layout(3, [(FIRST_ORDER, 2, "23,41"), (None, 3, "1,00"),
                                            (SECOND_ORDER, 5, "58,20")])}
    SITE.other_years = new_layout(0, [])
    cfg = de_config(tmp_path, attached)
    with pytest.raises(SystemExit) as stopped:
        app_mod.main(["--discover", "--config", str(cfg)])
    out = printed(capsys)
    assert stopped.value.code == 0, out
    assert sorted(known(tmp_path)) == ["Online:" + FIRST_ORDER, "Online:" + SECOND_ORDER], out
    assert "showed fewer orders than Amazon's own count" in out, out
    assert list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    assert touched() == []


def test_a_page_before_the_start_date_that_showed_too_few_is_paged_past(attached, tmp_path,
                                                                        capsys):
    """Twelve orders counted and one named on the first page, before the
    start date. The ones it did not show have no date to go by, so the
    next page is asked for, and the list is still one cut short (#497)."""
    first = new_layout(12, [(FIRST_ORDER, 2, "23,41"), (None, 3, "1,00")])
    first = first.replace("</section>", NEXT % (
        HISTORY + "?timeFilter=year-%d&startIndex=10" % THIS_YEAR) + "</section>")
    SITE.paged = {THIS_YEAR: [first, new_layout(12, [(SECOND_ORDER, 5, "58,20"),
                                                     ("111-0000000-0000009", 6, "7,00")])]}
    cfg = de_config(tmp_path, attached)
    with pytest.raises(SystemExit) as stopped:
        app_mod.main(["--discover", "--start-date", "%d-03-01" % THIS_YEAR,
                      "--config", str(cfg)])
    out = printed(capsys)
    assert stopped.value.code == 0, out
    assert pages_asked() == [0, 10], SITE.seen
    assert "showed fewer orders than Amazon's own count" in out, out
    assert listing_note(tmp_path)["complete"] is False
    assert not known(tmp_path)


# -- a year whose own count has no number in it (#282, #207) ---------------------------

def no_number_year(year: int, chosen=None, menu: bool = True, more: str = "",
                   orders=(), oldest=None) -> str:
    """A year's page as both testers' failure files count it on amazon.de.
    Amazon's count is in bold in the period menu's label, sixteen
    characters, and the same in every file from two accounts, so a phrase
    rather than a number. Its words are not in any file, so these are
    invented, letters and spaces with no digit. Under it are only products
    Amazon suggests, and nothing names an order. `chosen` is the year the
    period menu shows chosen, `menu` whether there is one at all, and
    `orders` any (order id, day, total) drawn with an invoice menu.
    `oldest` is the oldest year the menu offers, the account's first, by
    default the oldest of this year, last year and the two above."""
    chosen = year if chosen is None else chosen
    oldest = min(LAST_YEAR, year, chosen) if oldest is None else oldest
    options = "".join('<option value="year-%d"%s>%d</option>' % (
        y, " selected" if y == chosen else "", y)
        for y in range(THIS_YEAR, oldest - 1, -1))
    select = ('<select id="time-filter" name="timeFilter">'
              '<option value="months-3">past three months</option>%s</select>' % options
              if menu else "")
    cards = "".join(NEW_CARD % {"day": day, "year": year, "total": total,
                                "menu": INVOICE_MENU % oid}
                    for oid, day, total in orders)
    suggested = "".join('<a href="/dp/B00000000%d">Suggested product</a>' % n
                        for n in range(1, 6))
    return """<!doctype html><html><head><title>Your Orders</title></head><body>
<section><form action="/your-orders/orders"><label class="time-filter__label" for="time-filter">
<b>Nothing here yet</b> placed in</label>%s</form>
%s<div>%s</div>%s</section>%s</body></html>""" % (select, cards, suggested, more, WATCHED)


def orders_of(year: int, first: str = FIRST_ORDER, second: str = SECOND_ORDER) -> str:
    return orders_page(2, CARD % (year, "23.41", first, first)
                       + CARD % (year, "58.20", second, second))


def test_a_year_whose_count_has_no_number_is_empty_and_the_walk_goes_on(attached, tmp_path,
                                                                        capsys):
    """#207's run, as its files show it. The newest year has no orders on
    amazon.de, Amazon's count says so without a number, and the run used to
    stop there as a list that never came, before the year that has orders."""
    SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR), LAST_YEAR: orders_of(LAST_YEAR)}
    SITE.other_years = DECIDING
    cfg = de_config(tmp_path, attached)
    assert app_mod.main(["--discover", "--start-date", "%d-01-01" % LAST_YEAR,
                         "--config", str(cfg)]) == 0

    out = printed(capsys)
    assert "did not load" not in out and "Discovery complete" in out, out
    records = known(tmp_path)
    assert sorted(records) == ["Online:" + FIRST_ORDER, "Online:" + SECOND_ORDER], (records, out)
    assert records["Online:" + FIRST_ORDER]["purchase_date"] == "%d-01-02" % LAST_YEAR
    assert touched() == []


def test_a_history_that_ends_in_such_a_year_finishes_clean(attached, tmp_path, capsys):
    """#282's run. This year has orders, and last year's page says in words
    that it has none, which is where the history starts. The run finishes
    rather than stopping as though Amazon needed the person midway."""
    SITE.years = {THIS_YEAR: orders_of(THIS_YEAR), LAST_YEAR: no_number_year(LAST_YEAR)}
    SITE.other_years = DECIDING
    cfg = de_config(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0

    out = printed(capsys)
    assert "did not load" not in out and "Discovery complete" in out, out
    assert sorted(known(tmp_path)) == ["Online:" + FIRST_ORDER, "Online:" + SECOND_ORDER], out
    assert not any("year-%d" % (LAST_YEAR - 1) in s for s in SITE.seen), \
        "the walk ends at the year with none"


def test_such_a_count_on_a_page_for_another_year_still_stops(attached, tmp_path, capsys):
    """The period menu shows another year chosen, so the page is not this
    year's, and its count says nothing about this year."""
    SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR, chosen=LAST_YEAR)}
    SITE.other_years = DECIDING
    out = stopped_run(tmp_path, attached, capsys, "--pilot", "--year", str(THIS_YEAR))

    assert "orders did not load" in out, out
    assert not known(tmp_path)


def test_such_a_count_with_no_period_menu_still_stops(attached, tmp_path, capsys):
    """Nothing on the page says which year it is, so it is not taken as
    this year with none."""
    SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR, menu=False)}
    SITE.other_years = DECIDING
    out = stopped_run(tmp_path, attached, capsys, "--pilot", "--year", str(THIS_YEAR))

    assert "orders did not load" in out, out
    assert not known(tmp_path)


def test_such_a_count_beside_a_sign_in_field_is_not_an_empty_year(attached, tmp_path, capsys):
    SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR, more='<input id="ap_email">')}
    SITE.other_years = DECIDING
    out = stopped_run(tmp_path, attached, capsys, "--pilot", "--year", str(THIS_YEAR))

    assert "signed you out" in out or "orders did not load" in out, out
    assert "Discovery complete" not in out
    assert not known(tmp_path)


def test_an_order_beside_such_a_count_is_still_read(attached, tmp_path, capsys):
    """A count with no number never hides an order the page does name."""
    SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR, orders=[(FIRST_ORDER, 2, "23,41")])}
    SITE.other_years = no_number_year(LAST_YEAR)
    cfg = de_config(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0

    out = printed(capsys)
    assert sorted(known(tmp_path)) == ["Online:" + FIRST_ORDER], out
    assert touched() == []


def failure_file(tmp_path) -> dict:
    found = sorted((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    assert found, "a failure file is written"
    return json.loads(found[-1].read_text(encoding="utf-8"))


def test_the_failure_file_says_what_the_count_and_the_year_showed(attached, tmp_path, capsys):
    """#207's files could not say which year the run stopped at, or whether
    Amazon's count had a number in it. The file now says both, as yes or no
    and counts, and nothing of the count's own words."""
    SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR, chosen=LAST_YEAR)}
    SITE.other_years = DECIDING
    stopped_run(tmp_path, attached, capsys, "--pilot", "--year", str(THIS_YEAR))

    report = failure_file(tmp_path)
    said = report["extra"]["order_count"]
    assert said == {"shown": True, "has_a_number": False, "starts_with_a_number": False,
                    "length": len("Nothing here yet"), "year": THIS_YEAR,
                    "year_in_address": True, "period_menus": 1,
                    "year_chosen": False, "year_offered": True,
                    "year_is_oldest_offered": False}, said
    assert str(LAST_YEAR) not in json.dumps(said), "the account's first year is not written"
    text = json.dumps(report)
    assert "Nothing" not in text and "here yet" not in text


def test_the_failure_file_on_a_page_with_no_count_says_so(attached, tmp_path, capsys):
    out = stopped_run(tmp_path, attached, capsys, "--pilot", "--year", str(THIS_YEAR))

    assert "orders did not load" in out, out
    said = failure_file(tmp_path)["extra"]["order_count"]
    assert said["shown"] is False and said["period_menus"] == 0, said
    assert "year_chosen" not in said and "year_offered" not in said, said
    assert said["year"] == THIS_YEAR and said["year_in_address"] is True, said
    assert "has_a_number" not in said


# -- empty years inside a history, and a look that came too early (#282 review) --------

def walk(tmp_path, attached, capsys):
    cfg = de_config(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0
    return printed(capsys)


def opened(year: int) -> bool:
    return any("timeFilter=year-%d" % year in s for s in SITE.seen)


def test_a_year_with_none_inside_the_history_does_not_end_the_walk(attached, tmp_path, capsys):
    """Orders this year and two years ago, none last year. The year with
    none used to end the walk, as where an Amazon history starts, so the
    older orders were never looked for and the list was taken as whole. The
    walk now goes on to the oldest year Amazon's period menu offers."""
    older = THIS_YEAR - 2
    SITE.years = {THIS_YEAR: orders_of(THIS_YEAR),
                  LAST_YEAR: no_number_year(LAST_YEAR, oldest=older),
                  older: orders_of(older, "111-0000000-0000003", "111-0000000-0000004")}
    SITE.other_years = DECIDING
    out = walk(tmp_path, attached, capsys)

    assert "did not load" not in out and "Discovery complete" in out, out
    assert sorted(known(tmp_path)) == ["Online:111-0000000-%07d" % n for n in (1, 2, 3, 4)], out
    assert not opened(older - 2), "the walk ends at the menu's oldest year, the one below only looked at"
    assert listing_note(tmp_path)["complete"] is True


def test_two_years_with_none_inside_the_history_do_not_end_the_walk(attached, tmp_path, capsys):
    older = THIS_YEAR - 3
    SITE.years = {THIS_YEAR: orders_of(THIS_YEAR),
                  LAST_YEAR: no_number_year(LAST_YEAR, oldest=older),
                  THIS_YEAR - 2: no_number_year(THIS_YEAR - 2, oldest=older),
                  older: orders_of(older, "111-0000000-0000003", "111-0000000-0000004")}
    SITE.other_years = DECIDING
    out = walk(tmp_path, attached, capsys)

    assert "did not load" not in out and "Discovery complete" in out, out
    assert sorted(known(tmp_path)) == ["Online:111-0000000-%07d" % n for n in (1, 2, 3, 4)], out
    assert not opened(older - 2)
    assert listing_note(tmp_path)["complete"] is True


def test_a_history_whose_first_year_is_the_menus_oldest_ends_there(attached, tmp_path, capsys):
    """Orders in the menu's oldest year and none after it. The walk reads
    down to that year and ends, opening no year the menu does not offer."""
    older = THIS_YEAR - 2
    SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR, oldest=older),
                  LAST_YEAR: no_number_year(LAST_YEAR, oldest=older),
                  older: orders_of(older)}
    SITE.other_years = DECIDING
    out = walk(tmp_path, attached, capsys)

    assert "did not load" not in out and "Discovery complete" in out, out
    assert sorted(known(tmp_path)) == ["Online:" + FIRST_ORDER, "Online:" + SECOND_ORDER], out
    assert not opened(older - 2)
    assert listing_note(tmp_path)["complete"] is True


def test_a_history_that_ends_with_0_orders_still_ends_where_it_did(attached, tmp_path, capsys):
    """What worked before. amazon.com's "0 orders" is where the history
    starts, and the walk ends at the first such year after one with orders."""
    SITE.years = {THIS_YEAR: orders_of(THIS_YEAR), LAST_YEAR: EMPTY}
    SITE.other_years = DECIDING
    cfg = config_for(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0

    assert sorted(known(tmp_path)) == ["Online:" + FIRST_ORDER, "Online:" + SECOND_ORDER]
    assert not opened(LAST_YEAR - 1)
    assert listing_note(tmp_path)["complete"] is True


# The order the page draws a moment after it first showed none, as a list
# filled in by script would. It asks the server, and draws the order once
# the server says the app has looked.
LATE_ORDER = """<div id="late"></div><script>
(function wait() {
  fetch('/decision', {cache: 'no-store'}).then(r => r.text()).then(t => {
    if (t === 'decided') document.getElementById('late').innerHTML = %s;
    else setTimeout(wait, 400);
  }, () => setTimeout(wait, 400));
})();
</script>""" % json.dumps(NEW_CARD % {"day": 2, "year": THIS_YEAR, "total": "23,41",
                                     "menu": INVOICE_MENU % FIRST_ORDER})


def test_a_year_whose_order_comes_a_moment_late_is_not_read_as_empty(attached, tmp_path,
                                                                     capsys, monkeypatch):
    """The page first shows the count with no number and nothing else, and
    the order arrives just after the app looked. One look took the year as
    empty and the order was missed. A year with none must still say so a
    moment later."""
    real = site._order_count_text

    def look(page):
        said = real(page)
        SITE.decided.set()
        return said

    monkeypatch.setattr(site, "_order_count_text", look)
    SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR, more=LATE_ORDER)}
    SITE.other_years = no_number_year(LAST_YEAR)
    out = walk(tmp_path, attached, capsys)

    assert sorted(known(tmp_path)) == ["Online:" + FIRST_ORDER], out


def test_the_sign_in_check_inside_the_empty_year_reading(attached, server):
    """A sign-in field beside a count with no number on this year's page is
    not a year with none, read straight from the check rather than through
    the run, whose own session check would meet the field first."""
    sync = pytest.importorskip("playwright.sync_api")
    with sync.sync_playwright() as pw:
        browser = pw.chromium.connect_over_cdp(attached)
        page = browser.contexts[0].new_page()
        try:
            url = server + HISTORY + "?timeFilter=year-%d" % THIS_YEAR
            SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR)}
            page.goto(url)
            assert site.count_says_none(page, THIS_YEAR), "the control reads as empty"
            SITE.years = {THIS_YEAR: no_number_year(THIS_YEAR, more='<input id="ap_email">')}
            page.goto(url)
            assert not site.count_says_none(page, THIS_YEAR)
        finally:
            page.close()


# -- the menu's oldest year learned from any year's page (#282 re-review) ----------------

PLAIN_MENU = '<select id="time-filter" name="timeFilter"><option>past 3 months</option></select>'


def year_menu(chosen: int, oldest: int) -> str:
    return ('<select id="time-filter" name="timeFilter">'
            '<option value="months-3">past three months</option>%s</select>' % "".join(
                '<option value="year-%d"%s>%d</option>' % (y, " selected" if y == chosen else "", y)
                for y in range(THIS_YEAR, oldest - 1, -1)))


def with_year_menu(page: str, chosen: int, oldest: int) -> str:
    assert PLAIN_MENU in page
    return page.replace(PLAIN_MENU, year_menu(chosen, oldest))


def test_a_history_with_orders_in_every_year_the_menu_offers_ends_clean(attached, tmp_path,
                                                                        capsys):
    """amazon.de, orders in every year since the account opened, so no year
    says it has none. The walk used to open the year before the first, which
    the menu does not offer and which never draws a list, and stopped there
    on every run. It now ends at the menu's oldest year, read whole."""
    SITE.years = {THIS_YEAR: with_year_menu(orders_of(THIS_YEAR), THIS_YEAR, LAST_YEAR),
                  LAST_YEAR: with_year_menu(orders_of(LAST_YEAR, "111-0000000-0000003",
                                                      "111-0000000-0000004"),
                                            LAST_YEAR, LAST_YEAR)}
    SITE.other_years = DECIDING
    out = walk(tmp_path, attached, capsys)

    assert "did not load" not in out and "Discovery complete" in out, out
    assert sorted(known(tmp_path)) == ["Online:111-0000000-%07d" % n for n in (1, 2, 3, 4)], out
    assert not opened(LAST_YEAR - 2), "the year below the menu's oldest is only looked at"
    assert listing_note(tmp_path)["complete"] is True


def test_a_0_orders_year_inside_the_history_does_not_end_the_walk_where_the_menu_reads(
        attached, tmp_path, capsys):
    """amazon.com, where a year with none says "0 orders". With a period menu
    that offers older years, such a year inside the history no longer ends
    the walk, which goes on to the menu's oldest year."""
    older = THIS_YEAR - 2
    SITE.years = {THIS_YEAR: with_year_menu(orders_of(THIS_YEAR), THIS_YEAR, older),
                  LAST_YEAR: with_year_menu(EMPTY, LAST_YEAR, older),
                  older: with_year_menu(orders_of(older, "111-0000000-0000003",
                                                  "111-0000000-0000004"), older, older)}
    SITE.other_years = DECIDING
    cfg = config_for(tmp_path, attached)
    assert app_mod.main(["--discover", "--config", str(cfg)]) == 0

    out = printed(capsys)
    assert sorted(known(tmp_path)) == ["Online:111-0000000-%07d" % n for n in (1, 2, 3, 4)], out
    assert not opened(older - 2)
    assert listing_note(tmp_path)["complete"] is True


# The period menu taken away once the server says the year's page was taken,
# so a look made after that finds no menu.
MENU_GOES = """<script>
(function wait() {
  fetch('/decision', {cache: 'no-store'}).then(r => r.text()).then(t => {
    if (t === 'decided') document.querySelectorAll("select[name='timeFilter']")
                                 .forEach(e => e.remove());
    else setTimeout(wait, 150);
  }, () => setTimeout(wait, 150));
})();
</script>"""


def test_a_year_taken_as_empty_stays_empty_however_the_page_changes_after(attached, tmp_path,
                                                                          capsys, monkeypatch):
    """The year with none was taken on two looks. A look made after that, which
    found the page changed, made it an ordinary year with none, which ended
    the walk and missed the older orders. What decides is how the page was
    taken."""
    real = site.collect_cards

    def collect(page, *a, **k):
        # Only once last year's page, the one with none, has been taken.
        if "timeFilter=year-%d" % LAST_YEAR in (page.url or ""):
            SITE.decided.set()
            page.wait_for_timeout(800)
        return real(page, *a, **k)

    monkeypatch.setattr(site, "collect_cards", collect)
    older = THIS_YEAR - 2
    SITE.years = {THIS_YEAR: orders_of(THIS_YEAR),
                  LAST_YEAR: no_number_year(LAST_YEAR, oldest=older, more=MENU_GOES),
                  older: orders_of(older, "111-0000000-0000003", "111-0000000-0000004")}
    SITE.other_years = DECIDING
    out = walk(tmp_path, attached, capsys)

    assert sorted(known(tmp_path)) == ["Online:111-0000000-%07d" % n for n in (1, 2, 3, 4)], out
    assert not opened(older - 2)


# -- a period menu that offers fewer years than the history (#282 review, S1) -----------

def test_a_menu_that_leaves_out_older_years_with_orders_does_not_end_the_walk(
        attached, tmp_path, capsys):
    """The menu's oldest year has orders, and the year below it, which the
    menu does not offer, lists orders of its own. The walk used to end at
    the menu's oldest year and take the list as whole, those orders never
    looked for. It now reads on, and ends at the first year with none after
    them, as it did before #282."""
    older = LAST_YEAR - 1
    SITE.years = {THIS_YEAR: with_year_menu(orders_of(THIS_YEAR), THIS_YEAR, LAST_YEAR),
                  LAST_YEAR: with_year_menu(orders_of(LAST_YEAR, "111-0000000-0000003",
                                                      "111-0000000-0000004"),
                                            LAST_YEAR, LAST_YEAR),
                  older: with_year_menu(orders_of(older, "111-0000000-0000005",
                                                  "111-0000000-0000006"),
                                        THIS_YEAR, LAST_YEAR),
                  older - 1: with_year_menu(EMPTY, THIS_YEAR, LAST_YEAR)}
    SITE.other_years = DECIDING
    out = walk(tmp_path, attached, capsys)

    assert "did not load" not in out and "Discovery complete" in out, out
    assert sorted(known(tmp_path)) == ["Online:111-0000000-%07d" % n for n in range(1, 7)], out
    assert "offers no year before %d" % LAST_YEAR in out, out
    assert not opened(older - 2), "the walk ends at the first year with none after them"
    assert listing_note(tmp_path)["complete"] is True


def test_a_page_below_the_menu_that_shows_newer_orders_is_no_reason_to_read_on(
        attached, tmp_path, capsys):
    """The year below the menu's oldest falls back to another period, here
    this year's orders. Those are no sign of an older history, and the walk
    ends at the menu's oldest year as before, nothing more recorded."""
    SITE.years = {THIS_YEAR: with_year_menu(orders_of(THIS_YEAR), THIS_YEAR, LAST_YEAR),
                  LAST_YEAR: with_year_menu(orders_of(LAST_YEAR, "111-0000000-0000003",
                                                      "111-0000000-0000004"),
                                            LAST_YEAR, LAST_YEAR),
                  LAST_YEAR - 1: with_year_menu(orders_of(THIS_YEAR, "111-0000000-0000007",
                                                          "111-0000000-0000008"),
                                                THIS_YEAR, LAST_YEAR)}
    SITE.other_years = DECIDING
    out = walk(tmp_path, attached, capsys)

    assert "did not load" not in out and "Discovery complete" in out, out
    assert sorted(known(tmp_path)) == ["Online:111-0000000-%07d" % n for n in (1, 2, 3, 4)], out
    assert "offers no year before" not in out
    assert not opened(LAST_YEAR - 2)
    assert listing_note(tmp_path)["complete"] is True


def test_a_menu_oldest_year_with_no_orders_ends_the_walk_without_a_look(attached, tmp_path,
                                                                        capsys):
    older = THIS_YEAR - 2
    SITE.years = {THIS_YEAR: orders_of(THIS_YEAR),
                  LAST_YEAR: no_number_year(LAST_YEAR, oldest=older),
                  older: no_number_year(older, oldest=older)}
    SITE.other_years = DECIDING
    out = walk(tmp_path, attached, capsys)

    assert "did not load" not in out and "Discovery complete" in out, out
    assert not opened(older - 1)
    assert listing_note(tmp_path)["complete"] is True


def test_a_robot_check_below_the_menu_is_said_and_the_walk_ends_as_before(attached, tmp_path,
                                                                         capsys):
    """The look below the menu's oldest year meets Amazon's check. It says
    so in one line, and the walk ends where it did before the look was
    added."""
    SITE.years = {THIS_YEAR: with_year_menu(orders_of(THIS_YEAR), THIS_YEAR, LAST_YEAR),
                  LAST_YEAR: with_year_menu(orders_of(LAST_YEAR, "111-0000000-0000003",
                                                      "111-0000000-0000004"),
                                            LAST_YEAR, LAST_YEAR),
                  LAST_YEAR - 1: CHECK}
    SITE.other_years = DECIDING
    out = walk(tmp_path, attached, capsys)

    assert "was not looked at" in out, out
    assert sorted(known(tmp_path)) == ["Online:111-0000000-%07d" % n for n in (1, 2, 3, 4)], out
    assert not opened(LAST_YEAR - 2)
    assert listing_note(tmp_path)["complete"] is True
