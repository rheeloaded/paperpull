"""Scalable Capital's sign-in, Login and Diagnose's survey, on stand-in tabs.

Login says a session is signed in only when the mailbox answered (that case
is in test_a_mailbox_run.py, in a browser). On any other tab it names a
sign-in page or a check, or says the tab is not on the mailbox, and moves
no tab of the person's. Discover with no browser open says to sign in
first. Diagnose reads the page the person left open and follows, presses
and fetches nothing there. The sign-in window says to open the mailbox.

No browser is started. The page is a stand-in that writes down everything
asked of it, and every address and title in it is invented.
"""
import json
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import scalable_docs as app_mod
import scalable_site as site
from paperpull_core import run_reporting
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
        return self.text

    def all_inner_texts(self):
        return [self.text] if self.text else []

    def get_attribute(self, name):
        return ""


class Page:
    """A stand-in for a tab. `password` is how many password fields it has,
    `text` what its body says."""

    def __init__(self, url, password=0, text="Overview", title="Broker"):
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
        return Locator(self, selector, 1, "Postfach")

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
    Page("https://de.scalable.capital/a"),
    Page("https://de.scalable.capital/", text="Willkommen"),
])
def test_login_off_the_mailbox_never_says_a_session_is_signed_in(page, tmp_path, capsys,
                                                                 monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split()).lower()
    assert "the tab is not on your mailbox, so this cannot say whether you are signed in" in said
    assert "success" not in said
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked


@pytest.mark.parametrize("page", [
    Page("https://de.scalable.capital/a", password=1),
    Page("https://de.scalable.capital/secure-login"),
    Page("https://secure.scalable.capital/u/login/identifier?state=abc"),
])
def test_login_names_a_sign_in_page(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    assert "shows a sign-in page" in " ".join(capsys.readouterr().out.split())
    assert not page.asked.did("goto")


def test_login_opens_the_sign_in_page_only_in_a_tab_it_opened(tmp_path, capsys, monkeypatch):
    page = Page("about:blank")
    _login(tmp_path, monkeypatch, page, own=True)
    assert page.asked.did("goto") == [("goto", "https://de.scalable.capital/secure-login")]


def test_login_never_moves_a_tab_of_the_persons(tmp_path, capsys, monkeypatch):
    page = Page("https://www.elsewhere.test/")
    _login(tmp_path, monkeypatch, page, own=False)
    assert not page.asked.did("goto")
    assert "no tab is on scalable.capital" in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("text", ["Gib den Code ein, den wir dir geschickt haben",
                                  "Enter the code we sent you"])
def test_login_names_a_check(text, tmp_path, capsys, monkeypatch):
    page = Page("https://de.scalable.capital/a", text=text)
    _login(tmp_path, monkeypatch, page, own=False)
    assert "Security challenge detected" in capsys.readouterr().out


def test_an_ordinary_page_that_names_security_is_no_check():
    """A settings menu may name the second factor. Only a prompt counts."""
    page = Page("https://de.scalable.capital/a",
                text="Einstellungen Sicherheit Zwei-Faktor-Authentifizierung Postfach")
    assert site.detect_security_challenge(page) is None


def test_a_password_field_or_an_unreadable_page_is_signed_out():
    assert site.looks_signed_out(Page("https://de.scalable.capital/a", password=1))
    assert not site.looks_signed_out(Page("https://de.scalable.capital/a"))

    class Broken(Page):
        def locator(self, selector):
            raise RuntimeError("gone")
    assert site.looks_signed_out(Broken("https://de.scalable.capital/a"))
    assert site.looks_signed_out(Page(""))

    class Gone(Page):
        @property
        def url(self):
            raise RuntimeError("Target page, context or browser has been closed")

        @url.setter
        def url(self, value):
            pass
    assert site.looks_signed_out(Gone(""))


def test_the_sign_in_addresses_are_signed_out_and_the_broker_is_not():
    """The sign-in address the request names, and the host it hands over
    to, whose first page asks for the e-mail address with no password field
    on it. A page of the broker's own is left alone."""
    assert site.looks_signed_out(Page("https://de.scalable.capital/secure-login"))
    assert site.looks_signed_out(Page(
        "https://secure.scalable.capital/u/login/identifier?state=abc"))
    assert site.looks_signed_out(Page("https://SECURE.scalable.capital/authorize?x=1"))
    assert not site.looks_signed_out(Page("https://de.scalable.capital/broker/a"))


def test_record_will_not_start_on_the_e_mail_step_of_the_sign_in():
    """The core's recorder asks this app's checks, and the e-mail step has
    no password field for its own backstop to see."""
    rec = Recorder(Page("https://secure.scalable.capital/u/login/identifier?state=abc"),
                   is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                   is_safe_control=site.is_safe_control, provider="Scalable Capital")
    assert "not signed in yet" in rec.refusal()
    signed_in = Recorder(Page("https://de.scalable.capital/broker/a"),
                         is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                         is_safe_control=site.is_safe_control, provider="Scalable Capital")
    assert signed_in.refusal() is None


def _app(tmp_path, *argv):
    args = app_mod.build_parser().parse_args([*argv, "--config", str(_config(tmp_path))])
    return app_mod.App(args)


def test_three_refusals_leave_one_failure_file_with_both_reasons(tmp_path, monkeypatch):
    documents = [app_mod.Document(document_id="D-%d" % n, date="2031-03-03")
                 for n in range(4)]
    page = Page("https://de.scalable.capital/broker/a")
    asked = []

    def refused(page, *, document_id, **_):
        asked.append(document_id)
        return site.Fetched(site.REFUSED)

    def strftime(fmt):
        # The old reports could land on the same name in a fast run.
        return datetime(2031, 3, 3, 0, 0, len(asked)).strftime(fmt)

    monkeypatch.setattr(app_mod.failure, "time", SimpleNamespace(strftime=strftime))
    monkeypatch.setattr(app_mod.App, "cmd_discover", lambda self: None)
    monkeypatch.setattr(app_mod.App, "_select", lambda self: documents)
    monkeypatch.setattr(app_mod.App, "_on_its_site", lambda self: page)
    monkeypatch.setattr(app_mod.App, "_delay", lambda self: None)
    monkeypatch.setattr(site, "document_bytes", refused)
    monkeypatch.setattr(site, "last_counts", lambda: {"documents": len(documents)})

    with pytest.raises(SystemExit) as stop:
        app_mod.main(["--all", "--yes", "--config", str(_config(tmp_path))])

    assert stop.value.code == 0
    assert len(asked) == 3
    files = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    assert len(files) == 1
    report = json.loads(files[0].read_text(encoding="utf-8"))
    assert report["reason"] == "three documents in a row were refused"
    assert report["extra"]["mailbox"]["documents"] == 4
    assert report["first_failure"]["reason"] == "the document file was not taken"
    assert report["first_failure"]["extra"]["outcome"] == "refused"


def test_the_sign_in_window_opens_the_request_address_and_says_a_run_opens_the_mailbox(
        tmp_path, capsys, monkeypatch):
    opened = []

    def open_signin_browser(profile, port, url, prefer_real=False, mode="auto"):
        opened.append((port, url, prefer_real))
        return "Google Chrome"
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser", open_signin_browser)
    monkeypatch.setenv(run_reporting.MARK_ENV, "0" * 32)
    app = _app(tmp_path, "--open-browser")
    app.config["cdp_url"] = "http://127.0.0.1:9309"
    app.cmd_open_browser()
    assert opened == [("9309", "https://de.scalable.capital/secure-login", True)]
    said = " ".join(capsys.readouterr().out.split())
    assert "keep the window OPEN (a run opens the mailbox itself)" in said
    assert "press Try the newest few first" in said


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
    monkeypatch.setattr(app_mod.App, "page", lambda self: Page("https://de.scalable.capital/a"))
    with pytest.raises(SystemExit) as stop:
        app.cmd_record()
    assert stop.value.code == run_reporting.NOTHING_RECORDED


def test_a_recording_keeps_the_fields_of_a_graphql_answers_documents(tmp_path, monkeypatch):
    """Scalable's mailbox is a GraphQL answer whose documents sit four levels
    down, past what a recording keeps by default (#170)."""
    import paperpull_core.recorder as recorder
    asked = []
    monkeypatch.setattr(recorder, "record_session", lambda *a, **k: asked.append(k) or "x")
    app = _app(tmp_path, "--record")
    monkeypatch.setattr(app_mod.App, "page", lambda self: Page("https://de.scalable.capital/a"))
    app.cmd_record()
    assert asked and asked[0]["json_depth"] == 7


def test_diagnose_never_writes_the_account_holders_name(tmp_path, capsys, monkeypatch):
    """"Bill" is an ordinary word on the fixed list, so only the owner's
    name being private keeps it out."""
    cfg = _config(tmp_path)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["owner"] = "Bill Grant"
    cfg.write_text(json.dumps(data), encoding="utf-8")
    args = app_mod.build_parser().parse_args(["--diagnose", "--config", str(cfg)])
    app = app_mod.App(args)
    page = Page("https://de.scalable.capital/a", title="Bill Grant - Broker")
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": [site._page_summary(p)]})
    app.cmd_diagnose()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    assert "Bill" not in written and "Grant" not in written
    assert json.loads(written)["on_site"] is True
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked


def test_the_survey_reads_the_open_page_and_does_nothing_on_it():
    page = Page("https://de.scalable.capital/a/b?portfolioId=12345#top")
    report = site.survey(page, dwell_ms=0)
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] in ("goto", "on")], page.asked
    summary = report["pages"][0]
    assert summary["on_site"] is True
    assert "portfolio" not in summary["url"] and "12345" not in summary["url"]
    # The fragment too, which the redactor leaves and a page may route by.
    assert summary["url"] == "https://de.scalable.capital/a/b"
    assert {c["safe"] for c in summary["controls"]} == {True, False}
    assert report["mapped"] is False


def test_the_survey_reads_nothing_off_a_page_of_another_site():
    page = Page("https://www.elsewhere.test/private", title="Someone's page")
    summary = site.survey(page, dwell_ms=0)["pages"][0]
    assert summary["on_site"] is False
    assert summary["title"] == "" and "controls" not in summary
    assert "elsewhere" not in summary["url"]
