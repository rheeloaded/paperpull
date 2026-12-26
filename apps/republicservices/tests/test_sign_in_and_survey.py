"""Republic Services' sign-in window, Login, Record and Diagnose.

Login names a sign-in page or a check, says Success only when the invoices
show (test_the_invoice_list.py), and otherwise says it cannot tell. Resume
with nothing listed says so. Diagnose reads the page the person left open
and follows, presses and fetches nothing, its one script a read of the
invoice table. The sign-in window says to open the invoices and run the
pilot.

No browser is started. The page is a stand-in that writes down everything
asked of it, and every address and title in it is invented.
"""
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import republicservices_docs as app_mod
import republicservices_site as site
from paperpull_core import run_reporting
from paperpull_core.recorder import Recorder
from paperpull_core.run_reporting import PREFIX

# What a page can be asked that does something rather than read.
PRESSES = {"click", "dblclick", "tap", "check", "uncheck", "set_checked", "fill", "type",
           "press", "select_option", "dispatch_event", "set_input_files", "evaluate",
           "expose_binding", "route", "request"}


class Asked(list):
    def did(self, name):
        return [a for a in self if a[0] == name]


def acted(page, also=()):
    """What was asked of `page` that does something, the read of the
    invoice table (a script that only reads) left out."""
    return [a for a in page.asked
            if (a[0] in PRESSES or a[0] in also or a[0] == "goto")
            and not (a[0] == "evaluate" and a[1][:1] == (site._ROWS_JS,))]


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
        return self.text

    def all_inner_texts(self):
        return [self.text] if self.text else []

    def get_attribute(self, name):
        return ""


class Page:
    """A stand-in for a tab. `password` is how many password fields it has,
    `text` what its body says."""

    def __init__(self, url, password=0, text="Overview", title="My Account"):
        self.url, self.password, self.text, self._title = url, password, text, title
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
        return self._title

    def locator(self, selector):
        if "password" in selector:
            return Locator(self, selector, self.password)
        if selector == "body":
            return Locator(self, selector, 1, self.text)
        return Locator(self, selector, 1, "Statements")

    def get_by_role(self, role, **k):
        return Locator(self, role, 2, "Download PDF" if role == "link" else "Pay now")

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
        "document_types": ["Statement"],
        "default_start_date": "",
        "min_pdf_bytes": 2000, "max_path_length": 240,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5,
    }), encoding="utf-8")
    return cfg


@pytest.fixture
def no_browser(monkeypatch):
    """Discover attaches to the browser as every app's does, and asks it for
    no tab. The attach is counted, and asking for a tab fails the test."""
    attached = []

    def attach(self):
        attached.append(self)

    def no_tab(self):
        raise AssertionError("a tab was asked for")
    monkeypatch.setattr(app_mod.App, "browser", attach)
    monkeypatch.setattr(app_mod.App, "page", no_tab)
    return attached


@pytest.fixture
def in_a_terminal(monkeypatch):
    monkeypatch.delenv(run_reporting.MARK_ENV, raising=False)


def test_resume_with_nothing_listed_says_so_and_stops(tmp_path, capsys, no_browser,
                                                     in_a_terminal):
    with pytest.raises(SystemExit):
        app_mod.main(["--resume", "--config", str(_config(tmp_path))])
    out = capsys.readouterr().out
    said = " ".join(out.split())
    assert "have been listed yet" in said and "Pilot" in said
    assert not no_browser
    result = [line for line in out.splitlines() if line.startswith(PREFIX)]
    got = json.loads(result[-1][len(PREFIX):])
    assert got["stopped"] == 1 and got["new_files"] == 0, got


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
    Page("https://www.republicservices.com/a"),
    Page("https://www.republicservices.com/b", text="Welcome"),
])
def test_login_with_no_invoices_shown_never_says_signed_in(page, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(site, "LIST_WAIT_MS", 0)
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split()).lower()
    assert "cannot say whether you are signed in" in said
    assert "success" not in said and "you are signed in" not in said.replace(
        "whether you are signed in", "")
    assert not acted(page), page.asked


@pytest.mark.parametrize("page", [
    Page("https://www.republicservices.com/a", password=1),
    Page("https://www.republicservices.com/login"),
])
def test_login_names_a_sign_in_page(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    assert "shows a sign-in page" in " ".join(capsys.readouterr().out.split())
    assert not page.asked.did("goto")


def test_login_opens_the_sign_in_page_only_in_a_tab_it_opened(tmp_path, capsys, monkeypatch):
    page = Page("about:blank")
    _login(tmp_path, monkeypatch, page, own=True)
    assert page.asked.did("goto") == [
        ("goto", "https://www.republicservices.com/")]


def test_login_never_moves_a_tab_of_the_persons(tmp_path, capsys, monkeypatch):
    page = Page("https://www.elsewhere.test/")
    _login(tmp_path, monkeypatch, page, own=False)
    assert not page.asked.did("goto")
    assert "no tab is on republicservices.com" in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("text", ["Enter the code we sent you",
                                  "Your session has expired"])
def test_login_names_a_check(text, tmp_path, capsys, monkeypatch):
    page = Page("https://www.republicservices.com/a", text=text)
    _login(tmp_path, monkeypatch, page, own=False)
    assert "Security challenge detected" in capsys.readouterr().out


def test_an_ordinary_page_that_names_security_is_no_check():
    """A settings menu may name the second factor. Only a prompt counts."""
    page = Page("https://www.republicservices.com/a",
                text="Settings Security Two-step verification Statements")
    assert site.detect_security_challenge(page) is None


def test_a_password_field_or_an_unreadable_page_is_signed_out():
    assert site.looks_signed_out(Page("https://www.republicservices.com/a", password=1))
    assert not site.looks_signed_out(Page("https://www.republicservices.com/a"))

    class Broken(Page):
        def locator(self, selector):
            raise RuntimeError("gone")
    assert site.looks_signed_out(Broken("https://www.republicservices.com/a"))
    assert site.looks_signed_out(Page(""))

    class Gone(Page):
        @property
        def url(self):
            raise RuntimeError("Target page, context or browser has been closed")

        @url.setter
        def url(self, value):
            pass
    assert site.looks_signed_out(Gone(""))


def test_a_sign_in_address_is_signed_out_and_the_site_itself_is_not():
    """The usual words of a sign-in address, in any case and on any
    subdomain. The site's root, where the window opens, says nothing by its
    address, so only a password field there makes it a sign-in page."""
    assert site.looks_signed_out(Page("https://www.republicservices.com/login"))
    assert site.looks_signed_out(Page("https://www.republicservices.com/log-in?next=/a"))
    assert site.looks_signed_out(Page("https://www.republicservices.com/SignIn"))
    assert site.looks_signed_out(Page("https://ACCOUNT.republicservices.com/sign-in/a?b=1"))
    assert not site.looks_signed_out(Page("https://www.republicservices.com/"))
    assert not site.looks_signed_out(Page("https://www.republicservices.com/a/billing"))
    assert site.looks_signed_out(Page("https://www.republicservices.com/", password=1))


def test_the_sign_in_window_opens_the_site_the_request_names():
    """The request names only the site (#286), so its root, and no path
    guessed at."""
    assert site.URLS["login"] == "https://www.republicservices.com/"
    assert site.is_safe_url(site.URLS["login"]) and site.is_safe_url(site.URLS["home"])


def test_record_will_not_start_on_the_sign_in_address_before_its_form_is_drawn():
    """The core's recorder asks this app's checks, and a form not drawn yet
    has no password field for its own backstop to see."""
    rec = Recorder(Page("https://www.republicservices.com/login"),
                   is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                   is_safe_control=site.is_safe_control, provider="Republic Services")
    assert "not signed in yet" in rec.refusal()
    signed_in = Recorder(Page("https://www.republicservices.com/b"),
                         is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                         is_safe_control=site.is_safe_control, provider="Republic Services")
    assert signed_in.refusal() is None


def _app(tmp_path, *argv):
    args = app_mod.build_parser().parse_args([*argv, "--config", str(_config(tmp_path))])
    return app_mod.App(args)


def test_the_sign_in_window_opens_the_request_address_and_says_what_next(tmp_path, capsys,
                                                                         monkeypatch):
    opened = []

    def open_signin_browser(profile, port, url, prefer_real=False, mode="auto"):
        opened.append((port, url, prefer_real))
        return "Google Chrome"
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser", open_signin_browser)
    monkeypatch.setenv(run_reporting.MARK_ENV, "0" * 32)
    app = _app(tmp_path, "--open-browser")
    app.config["cdp_url"] = "http://127.0.0.1:9338"
    app.cmd_open_browser()
    assert opened == [("9338", "https://www.republicservices.com/", True)]
    said = " ".join(capsys.readouterr().out.split())
    assert "open the page that lists your invoices" in said
    assert run_reporting.after_sign_in() in said and "run the pilot" not in said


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
    monkeypatch.setattr(app_mod.App, "page", lambda self: Page("https://www.republicservices.com/a"))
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
    page = Page("https://www.republicservices.com/a", title="Bill Grant - My Account")
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": [site._page_summary(p)]})
    app.cmd_diagnose()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    assert "Bill" not in written and "Grant" not in written
    assert json.loads(written)["on_site"] is True
    assert not acted(page), page.asked


def test_the_survey_reads_the_open_page_and_does_nothing_on_it():
    page = Page("https://www.republicservices.com/a/b?accountId=12345#top")
    report = site.survey(page, dwell_ms=0)
    assert not acted(page, also=("on",)), page.asked
    summary = report["pages"][0]
    assert summary["on_site"] is True
    assert "account" not in summary["url"] and "12345" not in summary["url"]
    # The fragment too, which the redactor leaves and a page may route by.
    assert summary["url"] == "https://www.republicservices.com/a/b"
    assert {c["safe"] for c in summary["controls"]} == {True, False}
    assert report["mapped"] is True


def test_the_survey_reads_nothing_off_a_page_of_another_site():
    page = Page("https://www.elsewhere.test/private", title="Someone's page")
    summary = site.survey(page, dwell_ms=0)["pages"][0]
    assert summary["on_site"] is False
    assert summary["title"] == "" and "controls" not in summary
    assert "elsewhere" not in summary["url"]
