"""comdirect's sign-in, Login, Record and Diagnose, as the PostBox build has them.

Login names a sign-in page or a check, says connected only once the
PostBox rows show, opens the sign-in page only in a tab it opened, and
moves no tab of the person's. Diagnose reads the page the person left open
and follows, presses and fetches nothing. The sign-in window says to open
the PostBox. Every host but kunde.comdirect.de is off the site.

No browser is started. The page is a stand-in that writes down everything
asked of it, and every address and title in it is invented.
"""
import json
import subprocess
import sys
from io import StringIO
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import comdirect_docs as app_mod
import comdirect_site as site
from paperpull_core import run_reporting, signin_watch
from paperpull_core.recorder import Recorder

# What a page can be asked that does something rather than read.
PRESSES = {"click", "dblclick", "tap", "check", "uncheck", "set_checked", "fill", "type",
           "press", "select_option", "dispatch_event", "set_input_files", "evaluate",
           "expose_binding", "route", "request"}


class Asked(list):
    def did(self, name):
        return [a for a in self if a[0] == name]


class Locator:
    def __init__(self, page, selector, n=0, text=""):
        self.page, self.selector, self.n, self.text = page, selector, n, text

    def __getattr__(self, name):
        if name in PRESSES:
            def press(*a, **k):
                self.page.asked.append((name, self.selector))
            return press
        raise AttributeError(name)

    def count(self):
        self.page.asked.append(("count", self.selector))
        return self.n

    def nth(self, i):
        return Locator(self.page, self.selector, 1, self.text)

    def inner_text(self, timeout=None):
        self.page.asked.append(("inner_text", self.selector))
        return self.text

    def evaluate(self, script, markers, *, timeout):
        assert self.selector == "body" and script == site._CHALLENGE_JS
        self.page.asked.append(("challenge", self.selector))
        text = self.text.lower()[:2000]
        title = self.page._title.lower()
        return next((i for i, marker in enumerate(markers) if marker in title or marker in text), -1)

    def all_inner_texts(self):
        return [self.text] if self.text else []

    def get_attribute(self, name):
        return ""


class Page:
    """A stand-in for a tab. `password` is how many password fields it has,
    `text` what its body says."""

    def __init__(self, url, password=0, text="Overview", title="Banking", rows=0):
        self.url, self.password, self.text, self._title = url, password, text, title
        self.rows = rows
        self.asked = Asked()

    def __getattr__(self, name):
        if name in PRESSES:
            def press(*a, **k):
                self.asked.append((name, a))
            return press
        raise AttributeError(name)

    def is_closed(self):
        return False

    def title(self):
        self.asked.append(("title",))
        return self._title

    def locator(self, selector):
        if "password" in selector:
            return Locator(self, selector, self.password)
        if selector == "body":
            return Locator(self, selector, 1, self.text)
        if selector.startswith(site.ROWS):
            return Locator(self, selector, self.rows)
        return Locator(self, selector, 1, "Postbox")

    def get_by_role(self, role, **k):
        return Locator(self, role, 2, "PDF herunterladen" if role == "link" else "Kaufen")

    def goto(self, url, **k):
        self.asked.append(("goto", url))
        self.url = url

    def wait_for_timeout(self, ms):
        pass

    def on(self, *a):
        self.asked.append(("on", a))


def _config(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "document_types": ["Statement", "Securities Document", "Tax Document"],
        "default_start_date": "",
        "min_pdf_bytes": 2000, "max_path_length": 240,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5,
    }), encoding="utf-8")
    return cfg


@pytest.fixture
def in_a_terminal(monkeypatch):
    monkeypatch.delenv(run_reporting.MARK_ENV, raising=False)


def test_with_no_browser_open_discover_says_to_sign_in_first(tmp_path, capsys, monkeypatch,
                                                            in_a_terminal):
    """The attach fails the way it does at home with no browser on the port,
    and the run stops there, before the list is asked for."""
    class NoBrowser:
        class chromium:
            @staticmethod
            def connect_over_cdp(url):
                raise RuntimeError("connect ECONNREFUSED")

        def stop(self):
            pass

    class Starter:
        def start(self):
            return NoBrowser()
    import playwright.sync_api
    monkeypatch.setattr(playwright.sync_api, "sync_playwright", lambda: Starter())
    monkeypatch.setattr(site, "collect_documents",
                        lambda *a, **k: pytest.fail("the list was asked for"))
    with pytest.raises(SystemExit) as stop:
        app_mod.main(["--discover", "--config", str(_config(tmp_path))])
    assert stop.value.code == run_reporting.NOT_SIGNED_IN
    assert "Run login.bat first" in capsys.readouterr().err
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is False


def _login(tmp_path, monkeypatch, page, own):
    cfg = _config(tmp_path)
    args = app_mod.build_parser().parse_args(["--login", "--config", str(cfg)])
    app = app_mod.App(args)
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    monkeypatch.setattr(app_mod.tabs, "is_own", lambda tab: own)
    # This stand-in has no browser to pause and its goto records the call.
    context = Mock()
    context.new_cdp_session.return_value.send.return_value = {"frameTree": {"frame": {"id": "main"}}}
    monkeypatch.setattr(page, "context", context, raising=False)
    app.cmd_login()


@pytest.mark.parametrize("page", [
    Page("https://kunde.comdirect.de/itx/a"),
    Page("https://kunde.comdirect.de/", text="Willkommen"),
])
def test_login_says_connected_only_once_the_postbox_rows_show(page, tmp_path, capsys,
                                                              monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split())
    assert "Open the PostBox in the comdirect browser" in said
    assert "Connected to the comdirect PostBox" not in said
    page.rows = 2
    _login(tmp_path, monkeypatch, page, own=False)
    assert "Connected to the comdirect PostBox" in capsys.readouterr().out
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked


@pytest.mark.parametrize("page", [
    Page("https://kunde.comdirect.de/itx/a", password=1, rows=2),
    Page("https://kunde.comdirect.de/lp/wt/login"),
])
def test_login_names_a_sign_in_page(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    assert "shows a sign-in page" in " ".join(capsys.readouterr().out.split())
    assert not page.asked.did("goto")


def test_login_opens_the_sign_in_page_only_in_a_tab_it_opened(tmp_path, capsys, monkeypatch):
    page = Page("about:blank")
    _login(tmp_path, monkeypatch, page, own=True)
    assert page.asked.did("goto") == [("goto", "https://kunde.comdirect.de/lp/wt/login")]


def test_login_never_moves_a_tab_of_the_persons(tmp_path, capsys, monkeypatch):
    for url in ("https://www.elsewhere.test/", "https://comdirect.de/"):
        page = Page(url, rows=2)
        _login(tmp_path, monkeypatch, page, own=False)
        assert not page.asked.did("goto")
        assert "no tab is on comdirect's site" in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("text", ["Bitte TAN eingeben",
                                  "Enter the code we sent you"])
def test_login_names_a_check(text, tmp_path, capsys, monkeypatch):
    page = Page("https://kunde.comdirect.de/itx/a", text=text)
    _login(tmp_path, monkeypatch, page, own=False)
    assert "Security challenge detected" in capsys.readouterr().out


def test_an_ordinary_page_that_names_security_is_no_check():
    """A settings menu may name the second factor. Only a prompt counts."""
    page = Page("https://kunde.comdirect.de/itx/a",
                text="Einstellungen Sicherheit Zwei-Faktor-Authentifizierung Postbox")
    assert site.detect_security_challenge(page) is None


def test_a_password_field_or_an_unreadable_page_is_signed_out():
    assert site.looks_signed_out(Page("https://kunde.comdirect.de/itx/a", password=1))
    assert not site.looks_signed_out(Page("https://kunde.comdirect.de/itx/a"))

    class Broken(Page):
        def locator(self, selector):
            raise RuntimeError("gone")
    assert site.looks_signed_out(Broken("https://kunde.comdirect.de/itx/a"))
    assert site.looks_signed_out(Page(""))

    class Gone(Page):
        @property
        def url(self):
            raise RuntimeError("Target page, context or browser has been closed")

        @url.setter
        def url(self, value):
            pass
    assert site.looks_signed_out(Gone(""))


def test_the_sign_in_address_is_signed_out_and_the_bank_is_not():
    """The sign-in address the request names, in any case and with a query.
    The home page and a page of the bank's own are left alone."""
    assert site.looks_signed_out(Page("https://kunde.comdirect.de/lp/wt/login"))
    assert site.looks_signed_out(Page("https://KUNDE.comdirect.de/LP/WT/Login?a=1"))
    assert not site.looks_signed_out(Page("https://kunde.comdirect.de/"))
    assert not site.looks_signed_out(Page("https://kunde.comdirect.de/itx/a"))
    # Another of comdirect's hosts is off the site, so it is never signed in.
    assert site.looks_signed_out(Page("https://comdirect.de/"))


def test_record_will_not_start_on_the_sign_in_address_before_its_form_is_drawn():
    """The core's recorder asks this app's checks, and a form not drawn yet
    has no password field for its own backstop to see."""
    rec = Recorder(Page("https://kunde.comdirect.de/lp/wt/login"),
                   is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                   is_safe_control=site.is_safe_control, provider="comdirect")
    assert "not signed in yet" in rec.refusal()
    signed_in = Recorder(Page("https://kunde.comdirect.de/itx/a"),
                         is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                         is_safe_control=site.is_safe_control, provider="comdirect")
    assert signed_in.refusal() is None


def _app(tmp_path, *argv):
    args = app_mod.build_parser().parse_args([*argv, "--config", str(_config(tmp_path))])
    return app_mod.App(args)


def test_the_sign_in_window_opens_the_request_address_and_says_to_open_the_postbox(
        tmp_path, capsys, monkeypatch):
    opened = []

    def open_signin_browser(profile, port, url, prefer_real=False, mode="auto"):
        opened.append((port, url, prefer_real))
        return "Google Chrome"
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser", open_signin_browser)
    monkeypatch.setenv(run_reporting.MARK_ENV, "0" * 32)
    app = _app(tmp_path, "--open-browser")
    app.config["cdp_url"] = "http://127.0.0.1:9337"
    app.cmd_open_browser()
    assert opened == [("9337", "https://kunde.comdirect.de/lp/wt/login", True)]
    said = " ".join(capsys.readouterr().out.split())
    assert "Sign in, open the PostBox (Postfach, at the top right)" in said


@pytest.mark.parametrize("fragment", ["", "#documents"])
def test_auto_start_checks_for_visible_rows_only_on_the_postbox(capsys, monkeypatch, tmp_path, fragment):
    from playwright import sync_api

    monkeypatch.setattr(sync_api.BrowserType, "connect_over_cdp", lambda self, url, *, no_defaults: None)
    monkeypatch.setenv(run_reporting.MARK_ENV, "0" * 32)
    signin_watch.announce(site.URLS["login"])
    plan = json.loads(capsys.readouterr().out.split(" ", 2)[2])
    assert plan["ready"]["instruction"] == "After signing in, open the PostBox (Postfach, at the top right)."
    other_tabs = [
        {"type": "page", "targetId": "overview", "url": site.BASE + "/itx/overview", "title": "Banking"},
        {"type": "page", "targetId": "public", "url": "https://www.comdirect.de/itx/posteingangsuche",
         "title": "Banking"},
    ]
    postbox = {"url": site.BASE + "/itx/posteingangsuche?view=all" + fragment, "title": "PostBox"}
    local = "ws://127.0.0.1:9337/devtools/browser/example"
    endpoint = local
    connections = []
    transcript = tmp_path / "cdp"
    fake = {"endpoint": local, "tab": postbox, "otherTabs": other_tabs, "hidden": True,
            "selector": site.ROWS, "transcript": str(transcript)}
    stand_in = (Path(__file__).resolve().parents[3] / "core" / "tests" / "fixtures" /
                "signin_watch_cdp.js").read_text(encoding="utf-8")
    run = subprocess.run

    def open_local(url, timeout):
        assert url == "http://127.0.0.1:9337/json/version"
        return StringIO(json.dumps({"webSocketDebuggerUrl": endpoint}))

    def run_cdp(cmd, **options):
        socket, ready, *_ = json.loads(options["input"])
        connections.append(socket)
        assert ready["selector"] == site.ROWS + ":visible"
        assert ready["dialog_selectors"] == [site.ROWS, site.ROW_MENU]
        options["env"]["PAPERPULL_TEST_CDP"] = json.dumps(fake)
        return run([*cmd[:-1], stand_in + cmd[-1]], **options)

    monkeypatch.setattr(app_mod.browser_launcher, "open_local", open_local)
    monkeypatch.setattr(subprocess, "run", run_cdp)
    monkeypatch.setattr(signin_watch, "_probe_ready_page",
                        lambda port, ready, python: signin_watch._shows_ready_page(port, ready))
    monkeypatch.setattr(signin_watch, "read_tabs", lambda port: [*other_tabs, postbox])
    watch = signin_watch.Watch(plan)
    for _ in range(signin_watch.SETTLED_LOOKS):
        assert not watch.poll(9337)
    fake["hidden"] = False
    endpoint = "ws://elsewhere.example/devtools/browser/example"
    assert not watch.poll(9337)
    endpoint = local
    assert watch.poll(9337)
    assert connections == [local, local]
    commands = transcript.read_text().splitlines()
    assert commands.count("Target.attachToTarget") == commands.count("Runtime.evaluate") == 2


def test_a_sign_in_window_that_never_opened_says_so_to_the_panel(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser",
                        lambda *a, **k: None)
    with pytest.raises(SystemExit) as stop:
        _app(tmp_path, "--open-browser").cmd_open_browser()
    assert stop.value.code == run_reporting.NOTHING_OPENED


def test_a_recording_that_saved_nothing_says_so_to_the_panel(tmp_path, monkeypatch):
    import paperpull_core.recorder as recorder
    monkeypatch.setattr(recorder, "record_session", lambda *a, **k: None)
    app = _app(tmp_path, "--record")
    monkeypatch.setattr(app_mod.App, "page", lambda self: Page("https://kunde.comdirect.de/itx/a"))
    with pytest.raises(SystemExit) as stop:
        app.cmd_record()
    assert stop.value.code == run_reporting.NOTHING_RECORDED


def test_diagnose_never_writes_the_account_holders_name(tmp_path, capsys, monkeypatch):
    """"Bill" is an ordinary word on the fixed list, so only the owner's
    name being private keeps it out."""
    cfg = _config(tmp_path)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["owner"] = "Bill Grant"
    cfg.write_text(json.dumps(data), encoding="utf-8")
    args = app_mod.build_parser().parse_args(["--diagnose", "--config", str(cfg)])
    app = app_mod.App(args)
    page = Page("https://kunde.comdirect.de/itx/a", title="Bill Grant - Banking")
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": [site._page_summary(p)]})
    app.cmd_diagnose()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    assert "Bill" not in written and "Grant" not in written
    assert json.loads(written)["on_site"] is True
    # The rows are read by a script that only reads, which the browser test
    # of Diagnose holds to pressing nothing (test_postbox.py).
    assert not [a for a in page.asked if (a[0] in PRESSES and a[0] != "evaluate")
                or a[0] == "goto"], page.asked


def test_diagnose_checks_for_a_challenge_without_getting_the_body_or_title(tmp_path, monkeypatch):
    app = _app(tmp_path, "--diagnose")
    page = Page("https://kunde.comdirect.de/itx/a", rows=1,
                text="Help panel with private words. Try again later.", title="Private title")
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(site, "dialog_block", lambda p: None)
    app.cmd_diagnose()
    assert not page.asked.did("inner_text")
    assert not page.asked.did("title")
    assert page.asked.did("challenge") == [("challenge", "body")]


def test_a_back_button_in_a_help_panel_is_no_sign_of_another_page():
    class Back:
        def is_visible(self):
            return True

        def evaluate(self, script, selectors):
            if script == "(el, sel) => !!el.closest(sel)":
                return '[role="dialog"]' in selectors
            assert script == site._BACK_WORDS_JS
            return ""

    class Controls:
        def __init__(self, *items):
            self.items = list(items)

        def all(self):
            return self.items

    class PostBox:
        def get_by_role(self, role, *, name):
            return Controls(Back()) if role == "button" and name == site.PREV_LABEL else Controls()

        def locator(self, selector):
            return Controls()

        def evaluate(self, script, selector):
            return "Seite 1 von 1"

    assert site._shows_more(PostBox(), 1) is False


def test_the_survey_reads_the_open_page_and_does_nothing_on_it():
    page = Page("https://kunde.comdirect.de/a/b?accountId=12345#top")
    report = site.survey(page, dwell_ms=0)
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] in ("goto", "on")], page.asked
    summary = report["pages"][0]
    # Counts and yes or no only, no address, title or words of the page.
    assert summary == {"on_site": True, "headings": 1, "links": 2, "buttons": 2, "tabs": 2,
                       "menuitems": 2, "password_fields": 0}
    assert report["mapped"] is True


def test_the_survey_reads_nothing_off_a_page_of_another_site():
    page = Page("https://www.elsewhere.test/private", title="Someone's page")
    summary = site.survey(page, dwell_ms=0)["pages"][0]
    assert summary == {"on_site": False}
