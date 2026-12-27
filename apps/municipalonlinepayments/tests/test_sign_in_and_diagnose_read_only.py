"""Municipal Online Payments presses nothing, and its sign-in, Login, Record and
Diagnose read only.

Discover attaches to the browser as every app's does, and with no browser
open stops before the list is asked for. Login names a
sign-in page or a check and otherwise says it cannot tell, and never says a
session is signed in. Diagnose reads the page the person left open and
follows, presses and fetches nothing. The sign-in window says to open
Transactions and try the newest few, in the panel's words under the panel.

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
import municipalonlinepayments_docs as app_mod
import municipalonlinepayments_site as site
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

    def __init__(self, url, password=0, text="Overview", title="Banking", panels=0):
        self.url, self.password, self.text, self._title = url, password, text, title
        self.panels = panels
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
        if "tbl_transaction_history_list" in selector:
            return Locator(self, selector, self.panels)
        return Locator(self, selector, 1, "Statements")

    def get_by_role(self, role, **k):
        return Locator(self, role, 2, "Download" if role == "link" else "Pay now")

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
        "base_url": "https://exampleville.municipalonlinepayments.com",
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
    Page("https://exampleville.municipalonlinepayments.com/exampleville/a"),
    Page("https://exampleville.municipalonlinepayments.com/exampleville/b", text="Welcome"),
])
def test_login_without_transactions_never_says_signed_in(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split()).lower()
    assert "transactions is not on this page" in said
    assert "success" not in said and "signed in" not in said
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked


def test_login_says_signed_in_only_with_transactions_open(tmp_path, capsys, monkeypatch):
    page = Page("https://exampleville.municipalonlinepayments.com/exampleville/utilities/accounts/"
                "transactionhistory/1234567-7654321", panels=1)
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split())
    assert "Signed in, and Transactions is open" in said
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked


@pytest.mark.parametrize("page", [
    Page("https://exampleville.municipalonlinepayments.com/exampleville/a", password=1),
    Page("https://exampleville.municipalonlinepayments.com/exampleville/login"),
])
def test_login_names_a_sign_in_page(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    assert "shows a sign-in page" in " ".join(capsys.readouterr().out.split())
    assert not page.asked.did("goto")


def test_login_opens_the_sign_in_page_only_in_a_tab_it_opened(tmp_path, capsys, monkeypatch):
    page = Page("about:blank")
    _login(tmp_path, monkeypatch, page, own=True)
    assert page.asked.did("goto") == [
        ("goto", "https://exampleville.municipalonlinepayments.com/exampleville/utilities")]


def test_login_never_moves_a_tab_of_the_persons(tmp_path, capsys, monkeypatch):
    page = Page("https://www.elsewhere.test/")
    _login(tmp_path, monkeypatch, page, own=False)
    assert not page.asked.did("goto")
    assert "no tab is on your agency's portal" in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("text", ["Enter the code we sent you", "Press and hold to confirm"])
def test_login_names_a_check(text, tmp_path, capsys, monkeypatch):
    page = Page("https://exampleville.municipalonlinepayments.com/exampleville/a", text=text)
    _login(tmp_path, monkeypatch, page, own=False)
    assert "Security challenge detected" in capsys.readouterr().out


def test_an_ordinary_page_that_names_security_is_no_check():
    """A settings menu may name the second factor. Only a prompt counts."""
    page = Page("https://exampleville.municipalonlinepayments.com/exampleville/a",
                text="Settings Security Two-step verification Statements")
    assert site.detect_security_challenge(page) is None


def test_a_password_field_or_an_unreadable_page_is_signed_out():
    assert site.looks_signed_out(Page("https://exampleville.municipalonlinepayments.com/exampleville/a", password=1))
    assert not site.looks_signed_out(Page("https://exampleville.municipalonlinepayments.com/exampleville/a"))

    class Broken(Page):
        def locator(self, selector):
            raise RuntimeError("gone")
    assert site.looks_signed_out(Broken("https://exampleville.municipalonlinepayments.com/exampleville/a"))
    assert site.looks_signed_out(Page(""))

    class Gone(Page):
        @property
        def url(self):
            raise RuntimeError("Target page, context or browser has been closed")

        @url.setter
        def url(self, value):
            pass
    assert site.looks_signed_out(Gone(""))


def test_the_sign_in_addresses_are_signed_out_and_the_site_is_not():
    """The routes a sign-in is commonly drawn on, in any case, whichever of
    the provider's hosts draws it. The front page and a page of the
    account's own are left alone."""
    assert site.looks_signed_out(Page("https://exampleville.municipalonlinepayments.com/exampleville/login"))
    assert site.looks_signed_out(Page("https://exampleville.municipalonlinepayments.com/exampleville/signin?goto=https://exampleville.municipalonlinepayments.com/exampleville/"))
    assert site.looks_signed_out(Page("https://EXAMPLEVILLE.MUNICIPALONLINEPAYMENTS.COM/exampleville/Sign-In/a?b=1"))
    assert not site.looks_signed_out(Page("https://exampleville.municipalonlinepayments.com/exampleville/"))
    assert not site.looks_signed_out(Page("https://exampleville.municipalonlinepayments.com/exampleville/account/documents"))
    # Tyler's own hand-off and identity pages.
    assert site.looks_signed_out(Page("https://www.municipalonlinepayments.com/exampleville?signin=true"))
    assert site.looks_signed_out(Page("https://exampleville.municipalonlinepayments.com/member/AuthenticateTid"))
    assert site.looks_signed_out(Page("https://exampleville.municipalonlinepayments.com/exampleville/member/sessionexpired"))
    assert site.looks_signed_out(Page("https://exampleville.tylerportico.com/identity/x"))


def test_record_will_not_start_on_the_sign_in_address_before_its_form_is_drawn():
    """The core's recorder asks this app's checks, and a form not drawn yet
    has no password field for its own backstop to see."""
    rec = Recorder(Page("https://exampleville.municipalonlinepayments.com/exampleville/login"),
                   is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                   is_safe_control=site.is_safe_control, provider="Municipal Online Payments")
    assert "not signed in yet" in rec.refusal()
    signed_in = Recorder(Page("https://exampleville.municipalonlinepayments.com/exampleville/b"),
                         is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                         is_safe_control=site.is_safe_control, provider="Municipal Online Payments")
    assert signed_in.refusal() is None


def _app(tmp_path, *argv):
    args = app_mod.build_parser().parse_args([*argv, "--config", str(_config(tmp_path))])
    return app_mod.App(args)


def test_the_sign_in_window_opens_the_agencys_utility_pages(tmp_path, capsys, monkeypatch):
    opened = []

    def open_signin_browser(profile, port, url, prefer_real=False, mode="auto"):
        opened.append((port, url, prefer_real))
        return "Google Chrome"
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser", open_signin_browser)
    monkeypatch.setenv(run_reporting.MARK_ENV, "0" * 32)
    app = _app(tmp_path, "--open-browser")
    app.config["cdp_url"] = "http://127.0.0.1:9352"
    app.cmd_open_browser()
    assert opened == [("9352", "https://exampleville.municipalonlinepayments.com/exampleville/utilities", True)]
    said = " ".join(capsys.readouterr().out.split())
    assert "open Transactions for your account" in said
    assert "press Try the newest few first" in said and "Record steps" not in said


def test_with_no_agency_address_the_window_opens_the_front_page_and_says_how(tmp_path, capsys,
                                                                            monkeypatch):
    opened = []
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser",
                        lambda profile, port, url, **k: opened.append(url) or "Microsoft Edge")
    app = _app(tmp_path, "--open-browser")
    app_mod.site.configure("")
    app.cmd_open_browser()
    assert opened == ["https://www.municipalonlinepayments.com/"]
    said = " ".join(capsys.readouterr().out.split())
    assert '"base_url"' in said and "yourcity.municipalonlinepayments.com" in said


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
    monkeypatch.setattr(app_mod.App, "page", lambda self: Page("https://exampleville.municipalonlinepayments.com/exampleville/a"))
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
    page = Page("https://exampleville.municipalonlinepayments.com/exampleville/a", title="Bill Grant - Banking")
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": [site._page_summary(p)]})
    app.cmd_diagnose()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    assert "Bill" not in written and "Grant" not in written
    assert json.loads(written)["on_site"] is True
    # A built app reads the list with a page script, and presses and goes nowhere.
    assert not [a for a in page.asked if a[0] in PRESSES - {"evaluate"} or a[0] == "goto"], page.asked


def test_the_survey_reads_the_open_page_and_does_nothing_on_it():
    page = Page("https://exampleville.municipalonlinepayments.com/exampleville/a/b?accountId=12345#top")
    report = site.survey(page, dwell_ms=0)
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] in ("goto", "on")], page.asked
    summary = report["pages"][0]
    assert summary["on_site"] is True
    assert "account" not in summary["url"] and "12345" not in summary["url"]
    # The fragment too, which the redactor leaves and a page may route by.
    assert summary["url"] == "https://exampleville.municipalonlinepayments.com/exampleville/a/b"
    assert {c["safe"] for c in summary["controls"]} == {True, False}
    assert report["mapped"] is False


OTHER_CITY = "https://otherville.municipalonlinepayments.com/otherville/utilities"


def test_the_survey_reads_nothing_off_another_agencys_portal():
    """Another city's portal is on the same platform, and was read as this
    one's."""
    page = Page(OTHER_CITY, title="Otherville Utilities")
    summary = site.survey(page, dwell_ms=0)["pages"][0]
    assert summary["on_site"] is False
    assert summary["title"] == "" and "controls" not in summary
    assert "otherville" not in summary["url"]


def test_neither_diagnose_file_reads_another_agencys_portal(tmp_path, capsys, monkeypatch):
    from paperpull_core import failure
    page = Page(OTHER_CITY, title="Otherville Utilities")
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    read = []
    monkeypatch.setattr(failure, "page_facts", lambda *a, **k: read.append(a))
    app = _app(tmp_path, "--diagnose")
    app._work_page = page
    app.cmd_diagnose()
    # A tab of another agency is not read, so the run ends as one that
    # read nothing (#453).
    with pytest.raises(SystemExit) as out:
        app.write_survey()
    assert out.value.code == run_reporting.NOTHING_READ
    assert read == []
    folder = tmp_path / "out" / "Diagnostics"
    detailed = json.loads((folder / "diagnose-documents.json").read_text(encoding="utf-8"))
    assert detailed["tab_not_read"] is True and "survey" not in detailed
    assert detailed["why"] == "the tab was not at an address this app reads"
    assert "did not read the open tab" in capsys.readouterr().out


def test_the_survey_hides_the_account_number_in_the_path():
    page = Page("https://exampleville.municipalonlinepayments.com/exampleville/utilities/accounts/"
                "transactionhistory/1234567-7654321")
    summary = site.survey(page, dwell_ms=0)["pages"][0]
    assert "1234567" not in summary["url"] and "7654321" not in summary["url"]


def test_the_survey_reads_nothing_off_a_page_of_another_site():
    page = Page("https://www.elsewhere.test/private", title="Someone's page")
    summary = site.survey(page, dwell_ms=0)["pages"][0]
    assert summary["on_site"] is False
    assert summary["title"] == "" and "controls" not in summary
    assert "elsewhere" not in summary["url"]
