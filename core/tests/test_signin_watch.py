"""Whether a person has finished signing in and reached the page the app needs.

The panel starts Get new by itself once the person is signed in
(signin_watch), and a provider has 81 ways of signing in. So the rule is held
here to the data each app carries, and to a real browser's own list of tabs.
A wrong "signed in" is harmless but it is not wanted, so what looks like a
sign-in page or a second step is asked to stay one here, and every provider it
cannot tell is named, so a provider that stops being told is noticed.
"""
import importlib
import json
import subprocess
import sys
import threading
import time
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paperpull_core import browser as browser_launcher  # noqa: E402
from paperpull_core import signin_watch as watch  # noqa: E402
from paperpull_core import testkit  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
APPS = REPO / "apps"
SETTLED = watch.SETTLED_LOOKS

BANK = watch.plan_for("https://bank.example/login",
                      {"login": "https://bank.example/login", "home": "https://bank.example/",
                       "documents": "https://secure.bank.example/documents"},
                      ["/login", "/mfa"])
# A window that opened on the public home page, as Chase's does.
PUBLIC = watch.plan_for("https://www.shop.example/",
                        {"login": "https://www.shop.example/", "home": "https://secure.shop.example/",
                         "documents": "https://secure.shop.example/docs"},
                        ["/login"])
# A window opened on the account's own address, sent to sign in when signed out.
OWN = watch.plan_for("https://acct.example/billing",
                     {"login": "https://acct.example/billing", "documents": "https://acct.example/billing"},
                     ["/signin"])
READY = {"url": "https://bank.example/docs", "selector": "table tr:visible"}


def tab(url, title="Your account"):
    return {"url": url, "title": title}


def settles(plan, *tabs):
    w = watch.Watch(plan)
    return any(w.look(list(tabs)) for _ in range(SETTLED + 1))


def test_a_window_on_a_sign_in_page_that_leaves_it_is_signed_in():
    w = watch.Watch(BANK)
    assert not w.look([tab("https://bank.example/login", "Sign in")])
    # A page it passes through on the way is not enough.
    assert not w.look([tab("https://bank.example/summary")])
    assert not w.look([tab("https://bank.example/accounts")])
    assert not w.look([tab("https://bank.example/accounts")])
    assert w.look([tab("https://bank.example/accounts")])


def test_an_account_page_counts_at_once_even_if_no_sign_in_was_seen():
    assert settles(PUBLIC, tab("https://secure.shop.example/overview", "Accounts"))


@pytest.mark.parametrize("url, title", [
    ("https://bank.example/mfa/start", "Bank"),
    ("https://bank.example/verify", "Bank"),
    ("https://bank.example/two-step", "Bank"),
    ("https://bank.example/account/otp", "Bank"),
    ("https://bank.example/summary", "Enter your security code"),
    ("https://bank.example/summary", "Two-step verification"),
    ("https://bank.example/summary", "Confirm it's you"),
    ("https://bank.example/summary", "Just a moment..."),
    ("https://bank.example/forgot", "Bank"),
    ("https://bank.example/logout", "Signed out"),
])
def test_a_second_step_or_a_way_out_is_not_signed_in(url, title):
    assert not settles(BANK, tab(url, title))
    # Not on an account page's own address either.
    assert not settles(PUBLIC, tab("https://secure.shop.example/verify", "Enter your code"))


def test_a_public_page_after_a_public_start_is_not_signed_in():
    assert not settles(PUBLIC, tab("https://www.shop.example/deals", "Deals"))
    # The window has gone nowhere that says anything.
    assert not settles(PUBLIC, tab("https://www.shop.example/", "Welcome"))


def test_a_public_page_counts_after_a_sign_in_was_seen_there():
    w = watch.Watch(PUBLIC)
    w.look([tab("https://www.shop.example/login", "Sign in")])
    assert [w.look([tab("https://www.shop.example/orders")]) for _ in range(SETTLED)][-1]


def test_back_at_the_account_page_it_opened_on_counts_only_after_a_sign_in():
    w = watch.Watch(OWN)
    assert not any(w.look([tab("https://acct.example/billing", "Billing")]) for _ in range(SETTLED))
    w.look([tab("https://acct.example/signin", "Sign in")])
    assert [w.look([tab("https://acct.example/billing", "Billing")]) for _ in range(SETTLED)][-1]


def test_another_site_says_nothing():
    w = watch.Watch(BANK)
    assert not any(w.look([tab("https://mail.example/inbox", "Inbox")]) for _ in range(SETTLED + 1))
    assert not settles(BANK, tab("chrome://settings", "Settings"))


def test_a_page_still_loading_says_nothing():
    assert not settles(BANK, tab("https://bank.example/accounts", ""))


def test_a_tab_still_signing_in_beside_one_that_is_not_holds_the_wait():
    assert not settles(BANK, tab("https://bank.example/accounts"), tab("https://bank.example/login", "Sign in"))


def test_a_tab_on_a_new_address_starts_the_count_again():
    w = watch.Watch(BANK)
    w.look([tab("https://bank.example/one")])
    w.look([tab("https://bank.example/two")])
    assert not w.look([tab("https://bank.example/two")])


def test_a_provider_with_no_way_to_tell_has_no_plan():
    assert watch.plan_for("https://x.example/", {"login": "https://x.example/", "home": "https://x.example/"}, []) is None
    assert watch.plan_for("nowhere", {}, []) is None


def test_the_ready_page_can_have_a_query():
    page = READY["url"] + "?view=all"
    assert settles(dict(BANK, ready=READY), tab(page, "PostBox"))


def test_a_challenge_in_the_ready_pages_query_holds_the_wait(monkeypatch):
    current = tab(READY["url"] + "?challenge=otp", "PostBox")
    monkeypatch.setattr(watch, "read_tabs", lambda port: [current])
    monkeypatch.setattr(watch, "_probe_ready_page", lambda port, ready, python: True)
    w = watch.Watch(dict(BANK, ready=READY))
    assert [w.poll(9238) for _ in range(SETTLED)] == [False] * SETTLED

    current["url"] = READY["url"]
    assert [w.poll(9238) for _ in range(SETTLED)] == [False] * (SETTLED - 1) + [True]


def test_sign_in_markers_hold_the_wait_even_at_the_ready_address():
    plan = dict(BANK, ready=READY)
    assert not settles(plan, tab(READY["url"], "PostBox – Security check"))
    assert not settles(dict(plan, markers=["/docs"]), tab(READY["url"], "PostBox"))


@pytest.fixture()
def ready_browser(monkeypatch):
    from playwright import sync_api

    browser = SimpleNamespace(contexts=[SimpleNamespace(pages=[
        SimpleNamespace(url=READY["url"], locator=lambda selector: SimpleNamespace(count=lambda: 1))
    ])])
    chromium = SimpleNamespace(connect_over_cdp=lambda url, *, timeout, no_defaults: browser)
    monkeypatch.setattr(browser_launcher, "open_local",
                        lambda url, timeout: StringIO('{"webSocketDebuggerUrl":"ws://127.0.0.1:9238/browser"}'))
    monkeypatch.setattr(sync_api, "sync_playwright", lambda: nullcontext(SimpleNamespace(chromium=chromium)))
    return chromium, browser


def test_the_ready_probe_leaves_browser_defaults_alone(ready_browser):
    chromium, browser = ready_browser
    defaults = []

    def connect(url, *, timeout, no_defaults=False):
        defaults.append(no_defaults)
        return browser

    chromium.connect_over_cdp = connect
    assert watch._shows_ready_page(9238, READY)
    assert defaults == [True]


def test_a_challenge_after_reading_the_tabs_keeps_the_wait_open(ready_browser, monkeypatch):
    _, browser = ready_browser
    page = browser.contexts[0].pages[0]
    postbox = READY["url"] + "?view=all"
    monkeypatch.setattr(watch, "read_tabs", lambda port: [tab(postbox, "PostBox")])
    monkeypatch.setattr(watch, "_probe_ready_page",
                        lambda port, ready, python: watch._shows_ready_page(port, ready))

    w = watch.Watch(dict(BANK, ready=READY))
    for _ in range(SETTLED - 1):
        assert w.poll(9238) is False
    page.url = READY["url"] + "?challenge=otp"
    assert w.poll(9238) is False
    page.url = postbox
    assert w.poll(9238) is True


@pytest.mark.parametrize("provider", ["bank", "comdirect"])
def test_old_playwright_can_start_from_the_documents_address(provider, providers, monkeypatch, capsys):
    from playwright.sync_api import BrowserType

    def old_connect(self, url, *, timeout):
        pytest.fail("The sign-in wait must leave this browser alone")

    def probe(port, ready, python):
        pytest.fail("The sign-in wait must leave this browser alone")

    sites = {
        "bank": SimpleNamespace(URLS={"login": BANK["start"], "documents": READY["url"]},
                                LOGIN_URL_MARKERS=BANK["markers"], RUN_READY=READY),
        "comdirect": providers["comdirect"],
    }
    site = sites[provider]
    mark = "ab" * 16
    monkeypatch.setitem(sys.modules, f"{provider}_site", site)
    monkeypatch.setenv("PAPERPULL_RUN_MARK", mark)
    monkeypatch.setattr(BrowserType, "connect_over_cdp", old_connect)
    monkeypatch.setattr(watch, "_probe_ready_page", probe)
    start = site.URLS["login"]
    watch.announce(start)
    said = capsys.readouterr().out
    assert said.startswith(watch.PLAN_PREFIX + mark + " ")
    plan = json.loads(said.split(" ", 2)[2])
    assert plan == _plan(site)

    current = tab(start, "Sign in")
    monkeypatch.setattr(watch, "read_tabs", lambda port: [current])
    w = watch.Watch(plan)
    assert w.poll(9238) is False
    current.update(tab(site.RUN_READY["url"], "Documents"))
    assert [w.poll(9238) for _ in range(SETTLED)] == [False] * (SETTLED - 1) + [True]


def test_a_tab_closed_during_the_count_can_be_replaced(ready_browser, monkeypatch):
    from playwright._impl._errors import TargetClosedError

    _, browser = ready_browser
    page = browser.contexts[0].pages[0]

    def closed():
        raise TargetClosedError()

    monkeypatch.setattr(watch, "read_tabs", lambda port: [tab(READY["url"])])
    monkeypatch.setattr(watch, "_probe_ready_page",
                        lambda port, ready, python=None: watch._shows_ready_page(port, ready))
    w = watch.Watch(dict(BANK, ready=READY))
    for _ in range(SETTLED - 1):
        assert not w.poll(9238)
    browser.contexts[0].pages = [SimpleNamespace(
        url=READY["url"], locator=lambda selector: SimpleNamespace(count=closed))]
    assert w.poll(9238) is False
    browser.contexts[0].pages = [page]
    assert w.poll(9238) is True


def test_a_postbox_reload_during_the_count_keeps_the_wait_open(ready_browser, monkeypatch):
    from playwright.sync_api import Error

    _, browser = ready_browser
    ready = dict(READY, dialog_selectors=["table tr", "button"])
    reloaded = Error("Locator.evaluate_all: Execution context was destroyed, most likely because of a navigation")
    results = iter([reloaded, 0, 1])

    def evaluate_all(expression, selectors):
        result = next(results)
        if isinstance(result, Error):
            raise result
        return result

    browser.contexts[0].pages[0].locator = lambda selector: SimpleNamespace(evaluate_all=evaluate_all)
    monkeypatch.setattr(watch, "read_tabs", lambda port: [tab(ready["url"], "PostBox")])
    monkeypatch.setattr(watch, "_probe_ready_page",
                        lambda port, ready, python: watch._shows_ready_page(port, ready))
    w = watch.Watch(dict(BANK, ready=ready))
    assert [w.poll(9238) for _ in range(SETTLED + 2)] == [False] * (SETTLED + 1) + [True]


def test_an_unexpected_ready_probe_error_is_not_treated_as_no_rows(ready_browser):
    from playwright.sync_api import Error

    chromium, _ = ready_browser

    def broken_connect(url, **options):
        raise Error("Unexpected probe error")

    chromium.connect_over_cdp = broken_connect
    with pytest.raises(Error, match="Unexpected probe error"):
        watch._shows_ready_page(9238, READY)


def test_a_reset_during_the_ready_probe_can_be_retried(ready_browser, monkeypatch):
    from playwright.sync_api import Error

    chromium, browser = ready_browser
    answers = iter([Error("BrowserType.connect_over_cdp: WebSocket error: read ECONNRESET"), browser])

    def connect(url, *, timeout, no_defaults):
        answer = next(answers)
        if isinstance(answer, Error):
            raise answer
        return answer

    chromium.connect_over_cdp = connect
    monkeypatch.setattr(watch, "read_tabs", lambda port: [tab(READY["url"])])
    monkeypatch.setattr(watch, "_probe_ready_page",
                        lambda port, ready, python: watch._shows_ready_page(port, ready))
    w = watch.Watch(dict(BANK, ready=READY))
    for _ in range(SETTLED - 1):
        assert w.poll(9238) is False
    assert w.poll(9238) is False
    assert w.poll(9238) is True


@pytest.mark.parametrize("stage", ["connect", "count", "shutdown"])
def test_the_ready_probe_has_one_time_limit(monkeypatch, tmp_path, stage):
    from playwright import sync_api

    # Use the same browser stand-in in the probe process and in this process.
    reached = tmp_path / "reached"
    stand_in = """
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from time import sleep
from paperpull_core import browser
from playwright import sync_api

def stall(stage):
    if stage == %r:
        Path(%r).touch()
        sleep(4)

class Driver:
    def __enter__(self):
        return SimpleNamespace(chromium=SimpleNamespace(connect_over_cdp=self.connect))

    def __exit__(self, *args):
        stall("shutdown")

    def connect(self, url, *, timeout, no_defaults):
        stall("connect")
        page = SimpleNamespace(url=%r, locator=lambda selector: SimpleNamespace(count=self.count))
        return SimpleNamespace(contexts=[SimpleNamespace(pages=[page])])

    def count(self):
        stall("count")
        return 1

browser.open_local = lambda url, timeout: StringIO('{"webSocketDebuggerUrl":"ws://127.0.0.1:9238/browser"}')
sync_api.sync_playwright = Driver
""" % (stage, str(reached), READY["url"])
    with monkeypatch.context() as stand_in_patch:
        # Restore these even when the implementation checks the page in this process.
        stand_in_patch.setattr(browser_launcher, "open_local", browser_launcher.open_local)
        stand_in_patch.setattr(sync_api, "sync_playwright", sync_api.sync_playwright)
        exec(stand_in, {})
        run = subprocess.run

        def with_stand_in(cmd, **kwargs):
            cmd = [*cmd[:-1], "import sys; sys.path.insert(0, %r)\n" % str(REPO / "core")
                   + stand_in + cmd[-1]]
            return run(cmd, **kwargs)

        stand_in_patch.setattr(subprocess, "run", with_stand_in)
        stand_in_patch.setattr(watch, "READY_PROBE_SECONDS", 1.5, raising=False)
        stand_in_patch.setattr(watch, "read_tabs", lambda port: [tab(READY["url"])])
        w = watch.Watch(dict(BANK, ready=READY))
        for _ in range(SETTLED - 1):
            assert not w.poll(9238)
        started = time.monotonic()
        result = w.poll(9238)
    assert reached.exists()
    assert time.monotonic() - started < 3
    assert result is False


# -- every provider ---------------------------------------------------------------

# Their sign-in leaves no address to tell it by, so the window is left to the
# person to come back from, as it always was. A name added here is a provider
# whose sign-in no longer starts by itself. CIBC's sign-on and its banking
# pages are one page that routes by its fragment, and its window opens at
# the site's root, which says nothing (a first shell, #204). Cloudflare's
# window opens at the Dashboard's root, and its Invoices page sits under an
# account id only the person's own session knows, so it names no page to
# tell a sign-in by (#238). Raisin's window opens at www.raisin.com's root,
# and its dashboard is known only by the customer number in its address,
# which no setting names, so it names no page to tell a sign-in by either.
# Republic Services' window opens at the site's root too, the only address
# its request names, and the invoices page's address was never recorded,
# so it names no account page (#286).
# CHECK24's opens at the Kundenbereich's root, the only address its request
# names, which shows a sign-in or the person's contracts alike (#290).
# AOK's opens at Meine AOK's root, the only address its request names, which
# shows a sign-in or the person's overview alike (#303).
# The Progressive, Office Depot and Sam's Club shells open the site's own
# front page, the only address their requests name, so they name no page to
# tell a sign-in by until a recording shows where it is drawn (#369, #370, #371).
# Rocket Mortgage opens rocket.com, so it waits for a recording too (#387).
CANNOT_TELL = {"aok", "applecard", "bofa", "check24", "cibc", "cloudflare", "fairfaxwater", "mypay", "paylocity",
               "officedepot", "progressive", "raisin", "republicservices", "rocketmortgage", "samsclub", "ukg"}
# What each provider's own documents address reads as, of the ones with one,
# when it is not an account page.
DOCUMENTS_NOT_AN_ACCOUNT_PAGE = {"ibkr", "simmons"}


def _sites():
    for folder in sorted(APPS.iterdir()):
        found = list(folder.glob("*_site.py"))
        if found:
            yield folder, found[0]


def _load(folder, path, monkeypatch):
    monkeypatch.syspath_prepend(str(folder))
    for name in ("storage", path.stem):
        sys.modules.pop(name, None)
    try:
        return importlib.import_module(path.stem)
    finally:
        sys.modules.pop("storage", None)
        sys.modules.pop(path.stem, None)


@pytest.fixture(scope="module")
def providers():
    made = {}
    for folder, path in _sites():
        mp = pytest.MonkeyPatch()
        try:
            made[folder.name] = _load(folder, path, mp)
        finally:
            mp.undo()
    return made


def _plan(site):
    urls = site.URLS
    start = urls.get("login") or urls.get("documents") or urls.get("home") or ""
    return watch.plan_for(start, urls, getattr(site, "LOGIN_URL_MARKERS", ()) or ())


def test_a_blocking_dialog_keeps_the_postbox_waiting(providers, ready_browser):
    _, browser = ready_browser
    site = providers["comdirect"]
    ready = site.RUN_READY
    covered = True

    def count_when_clear(expression, selectors):
        assert watch.ROW_DIALOG_SHOWN_JS in expression
        assert selectors == [site.ROWS, site.ROW_MENU]
        return 0 if covered else 1

    def locator(selector):
        assert selector == site.ROWS + ":visible"
        return SimpleNamespace(count=lambda: 1, evaluate_all=count_when_clear)

    browser.contexts[0].pages = [SimpleNamespace(url=ready["url"], locator=locator)]
    assert watch._shows_ready_page(9238, ready) is False
    covered = False
    assert watch._shows_ready_page(9238, ready) is True


def test_every_provider_is_watched_or_is_named_as_one_that_cannot_be(providers):
    assert {n for n, s in providers.items() if _plan(s) is None} == CANNOT_TELL
    assert len(providers) >= 81


def test_each_providers_own_sign_in_page_is_never_called_signed_in(providers):
    for name, site in sorted(providers.items()):
        plan = _plan(site)
        login = site.URLS.get("login")
        if plan and login:
            assert not settles(plan, tab(login, "Sign in")), name


def test_each_providers_documents_are_an_account_page(providers):
    wrong = []
    for name, site in sorted(providers.items()):
        plan, documents = _plan(site), site.URLS.get("documents")
        if plan and documents and not plan["start_is_inside"] and documents != plan["start"]:
            if watch._place(documents, "Documents", plan) != watch.AN_ACCOUNT_PAGE:
                wrong.append(name)
    assert set(wrong) == DOCUMENTS_NOT_AN_ACCOUNT_PAGE


# -- said by the run, read by the panel --------------------------------------------

def test_a_marked_plan_line_is_what_a_run_under_the_panel_says(monkeypatch, capsys):
    site = type(sys)("bank_site")
    site.URLS = {"login": "https://bank.example/login", "documents": "https://bank.example/docs"}
    site.LOGIN_URL_MARKERS = ["/login"]
    monkeypatch.setitem(sys.modules, "bank_site", site)
    mark = "ab" * 16
    monkeypatch.setenv("PAPERPULL_RUN_MARK", mark)
    watch.announce("https://bank.example/login")
    said = capsys.readouterr().out
    assert said.startswith(watch.PLAN_PREFIX + mark + " ")
    plan = json.loads(said.split(mark + " ", 1)[1])
    assert plan["start"] == "https://bank.example/login" and plan["dedicated"] is True


def test_a_first_shell_says_nothing_to_watch(monkeypatch, capsys):
    """A shell downloads nothing yet, so a Get new after its sign-in would
    only stop and leave the account offering Continue. The same site with
    NOT_MAPPED empty, as a built app's is, says its plan."""
    site = type(sys)("bank_site")
    site.URLS = {"login": "https://bank.example/login", "documents": "https://bank.example/docs"}
    site.LOGIN_URL_MARKERS = ["/login"]
    site.NOT_MAPPED = "Bank is not built yet."
    monkeypatch.setitem(sys.modules, "bank_site", site)
    monkeypatch.setenv("PAPERPULL_RUN_MARK", "ab" * 16)
    watch.announce("https://bank.example/login")
    assert capsys.readouterr().out == ""
    site.NOT_MAPPED = ""
    watch.announce("https://bank.example/login")
    assert capsys.readouterr().out.startswith(watch.PLAN_PREFIX)


def test_the_first_shells_here_say_nothing_to_watch(providers, monkeypatch, capsys):
    """Every app whose site says it is not mapped yet, through announce
    itself with that app's own site the one imported."""
    shells = sorted(n for n, s in providers.items() if getattr(s, "NOT_MAPPED", ""))
    assert {"cibc", "mbna", "officedepot", "progressive", "rocketmortgage", "samsclub"} <= set(shells)
    monkeypatch.setenv("PAPERPULL_RUN_MARK", "ab" * 16)
    for name in shells:
        site = providers[name]
        monkeypatch.setattr(watch, "_this_runs_site", lambda site=site: site)
        watch.announce(site.URLS["login"])
        assert capsys.readouterr().out == "", name


def test_every_first_shell_is_one_the_panel_knows(providers):
    """The panel reads no app's site, so it knows a first shell from
    gui/providers.json, "shell": true, and leaves it out of Get new for all,
    never offers it Continue, and names Record steps after its sign-in. Held
    here to NOT_MAPPED, the mark announce reads, for every app, so a shell
    built into a downloader leaves the panel's shells with it and a new shell
    joins them. A shell has downloaded nothing, so it is never called tested."""
    cards = json.loads((REPO / "gui" / "providers.json").read_text(encoding="utf-8"))["providers"]
    assert sorted(cards) == sorted(providers)
    shells = {n for n, s in providers.items() if getattr(s, "NOT_MAPPED", "")}
    marked = {slug for slug, card in cards.items() if card.get("shell") is True}
    assert {"cibc", "mbna", "officedepot", "progressive", "rocketmortgage", "samsclub"} <= shells
    assert marked == shells
    assert all(card.get("shell", False) in (True, False) for card in cards.values())
    assert all(cards[slug].get("tested", True) is False for slug in marked)


def test_a_run_from_a_terminal_says_nothing(monkeypatch, capsys):
    monkeypatch.delenv("PAPERPULL_RUN_MARK", raising=False)
    watch.announce("https://bank.example/login")
    assert capsys.readouterr().out == ""


def test_a_sign_in_that_opened_a_window_says_what_to_watch(monkeypatch):
    said = []
    monkeypatch.setattr(watch, "announce", said.append)
    wrapped = browser_launcher._says_what_to_watch(lambda profile, port, url, **kw: "Chrome")
    assert wrapped("p", "9222", "https://bank.example/login") == "Chrome"
    assert said == ["https://bank.example/login"]
    # And one that did not open says nothing.
    wrapped = browser_launcher._says_what_to_watch(lambda profile, port, url, **kw: None)
    assert wrapped("p", "9222", "https://bank.example/login") is None
    assert len(said) == 1


# -- a real browser, its own list of tabs, a stand-in site ----------------------------

PAGES = {"/login": "Sign in", "/two-step": "Enter your code", "/accounts": "Your accounts"}


class _Site(BaseHTTPRequestHandler):
    def do_GET(self):
        body = ("<title>%s</title><p>hi" % PAGES.get(self.path, "?")).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def site():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield "http://127.0.0.1:%d" % server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module")
def tab_in_a_browser(tmp_path_factory):
    pytest.importorskip("playwright.sync_api")
    found = browser_launcher.browser_candidates(mode=browser_launcher.BUNDLED)
    if not found:
        pytest.skip("no browser to drive")
    from playwright.sync_api import sync_playwright
    try:
        with testkit.drawn_browser(found[0][1], lambda: tmp_path_factory.mktemp("profile")) as url:
            driver = sync_playwright().start()
            try:
                yield driver.chromium.connect_over_cdp(url).contexts[0], url
            finally:
                driver.stop()
    except testkit.NoDebugPort:
        pytest.skip("the browser opened no debugging port")


def test_a_real_window_is_watched_through_its_debugging_port(site, tab_in_a_browser):
    ctx, url = tab_in_a_browser
    port = int(url.rsplit(":", 1)[1])
    plan = watch.plan_for(site + "/login", {"login": site + "/login", "documents": site + "/docs"}, ["/login"])
    w = watch.Watch(plan)
    page = ctx.new_page()

    def looks():
        return [w.look(watch.read_tabs(port)) for _ in range(SETTLED + 1)]

    page.goto(site + "/login")
    assert not any(looks())
    # The second step, whose address says nothing but whose title does.
    page.goto(site + "/two-step")
    assert not any(looks())
    page.goto(site + "/accounts")
    assert any(looks())


def test_no_browser_on_the_port_is_no_list():
    assert watch.read_tabs(1) is None
