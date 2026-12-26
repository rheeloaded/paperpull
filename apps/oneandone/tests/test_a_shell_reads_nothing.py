"""This first build of 1&1 reads nothing and presses nothing.

Discover, Pilot, Run All and Resume say it is not built yet, to Record
instead, and stop as a run that stopped, never as a clean run that found
nothing. Discover attaches to the browser as every app's does and asks it
for no tab, and Resume, with nothing listed, never reaches it. Login names a
sign-in page or a check and otherwise says it cannot tell, and never says a
session is signed in. Diagnose reads the page the person left open and
follows, presses and fetches nothing. The sign-in window says to record one
trip, in the panel's words under the panel.

No browser is started. The page is a stand-in that writes down everything
asked of it, and every address and title in it is invented.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import oneandone_docs as app_mod
import oneandone_site as site
from paperpull_core import recorder, run_reporting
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

    def __init__(self, url, password=0, text="Overview", title="Banking", sign_out=False):
        self.url, self.password, self.text, self._title = url, password, text, title
        self.sign_out = sign_out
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
        self.asked.append(("locator", selector))
        if "password" in selector:
            return Locator(self, selector, self.password)
        if "one-time-code" in selector:
            return Locator(self, selector, getattr(self, "code_fields", 0))
        if selector == "body":
            return Locator(self, selector, 1, self.text)
        return Locator(self, selector, 1, "Statements")

    def get_by_role(self, role, **k):
        if "name" in k:
            matched = self.sign_out and role == "button" and k["name"].fullmatch("Sign out")
            return Locator(self, role, int(bool(matched)))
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


@pytest.mark.parametrize("command", ["--discover", "--pilot", "--all", "--resume", "--dry-run"])
def test_a_run_says_it_is_not_built_and_stops(command, tmp_path, capsys, no_browser, in_a_terminal):
    cfg = _config(tmp_path)
    with pytest.raises(SystemExit) as stop:
        app_mod.main([command, "--config", str(cfg)])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    said = " ".join(out.split())
    if command == "--resume":
        # Resume reads no list, and none was ever read, which the core says
        # in its own words, pointing at Pilot.
        assert "have been listed yet" in said and "Pilot" in said
        assert not no_browser
    else:
        assert "1&1 is not built yet" in said
        assert "then run record," in said
        for message in (said, site.NOT_MAPPED):
            assert ("Then check the recording for private details and attach it "
                    "to issue #306.") in message
        assert len(no_browser) == 1
    result = [line for line in out.splitlines() if line.startswith(PREFIX)]
    assert result, out
    payload = result[-1][len(PREFIX):]
    # The panel's mark comes first when the panel started the run.
    got = json.loads(payload if payload.startswith("{") else payload.split(" ", 1)[1])
    assert got["stopped"] == 1 and got["new_files"] == 0, got
    out_dir = tmp_path / "out"
    assert not list(out_dir.rglob("*.pdf"))
    discovery = out_dir / "discovery.json"
    assert not discovery.exists() or json.loads(discovery.read_text(encoding="utf-8")) in ({}, [])


def test_under_the_panel_a_run_names_the_panels_record_button(tmp_path, capsys, no_browser,
                                                               monkeypatch):
    monkeypatch.setenv(run_reporting.MARK_ENV, "0" * 32)
    with pytest.raises(SystemExit):
        app_mod.main(["--pilot", "--config", str(_config(tmp_path))])
    said = " ".join(capsys.readouterr().out.split())
    assert "then press Record steps (More, then Get help), and click" in said
    assert "run record" not in said


@pytest.mark.parametrize("command", ["--discover", "--pilot"])
def test_a_listing_is_never_noted_whole(command, tmp_path, capsys, no_browser):
    cfg = _config(tmp_path)
    with pytest.raises(SystemExit):
        app_mod.main([command, "--config", str(cfg)])
    note = json.loads((tmp_path / "out" / "last-listing.json").read_text(encoding="utf-8"))
    assert note["complete"] is False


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


def test_the_site_refuses_a_list_and_a_document():
    page = Page("https://control-center.1und1.de/a")
    with pytest.raises(site.NotBuilt):
        site.collect_documents(page)
    with pytest.raises(site.NotBuilt):
        site.download_document(page, "Account Statement", "2026-03-31", Path("x.pdf"))
    assert not page.asked


def test_a_document_already_listed_stops_the_run_and_nothing_is_pressed(tmp_path, capsys, monkeypatch):
    cfg = _config(tmp_path)
    args = app_mod.build_parser().parse_args(["--pilot", "--config", str(cfg)])
    app = app_mod.App(args)
    page = Page("https://control-center.1und1.de/a")
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    doc = app_mod.Document(title="Document", category="Other Document", summary="Document",
                           date="2026-03-31", account="Account 1111")
    with pytest.raises(SystemExit) as stop:
        app.process([doc])
    assert stop.value.code == 0
    assert "1&1 is not built yet" in " ".join(capsys.readouterr().out.split())
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked
    assert not list((tmp_path / "out").rglob("*.pdf"))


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
    Page("https://control-center.1und1.de/a"),
    Page("https://account.1und1.de/b", text="Welcome"),
])
def test_login_never_says_a_session_is_signed_in(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split()).lower()
    assert "cannot tell whether you are signed in" in said
    assert "success" not in said and "you are signed in" not in said.replace(
        "whether you are signed in", "")
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked


@pytest.mark.parametrize("page", [
    Page("https://control-center.1und1.de/a", password=1),
    Page("https://control-center.1und1.de/login"),
])
def test_login_names_a_sign_in_page(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    assert "shows a sign-in page" in " ".join(capsys.readouterr().out.split())
    assert not page.asked.did("goto")


def test_login_opens_the_sign_in_page_only_in_a_tab_it_opened(tmp_path, capsys, monkeypatch):
    page = Page("about:blank")
    _login(tmp_path, monkeypatch, page, own=True)
    assert page.asked.did("goto") == [
        ("goto", "https://control-center.1und1.de/")]


def test_login_never_reads_or_moves_a_tab_on_another_site(tmp_path, capsys, monkeypatch):
    page = Page("https://www.elsewhere.test/")
    _login(tmp_path, monkeypatch, page, own=False)
    assert not page.asked
    assert "no tab is on 1&1's site" in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("text", ["Enter the code we sent you", "Press and hold to confirm"])
def test_login_names_a_check(text, tmp_path, capsys, monkeypatch):
    page = Page("https://control-center.1und1.de/a", text=text)
    _login(tmp_path, monkeypatch, page, own=False)
    assert "Security challenge detected" in capsys.readouterr().out


def test_an_ordinary_page_that_names_security_is_no_check():
    """A settings menu may name the second factor. Only a prompt counts."""
    page = Page("https://control-center.1und1.de/a",
                text="Settings Security Two-step verification Statements")
    assert site.detect_security_challenge(page) is None


def test_a_password_field_or_an_unreadable_page_is_signed_out():
    assert site.looks_signed_out(Page("https://control-center.1und1.de/a", password=1))
    assert not site.looks_signed_out(Page("https://control-center.1und1.de/a"))

    class Broken(Page):
        def locator(self, selector):
            raise RuntimeError("gone")
    assert site.looks_signed_out(Broken("https://control-center.1und1.de/a"))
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
    assert site.looks_signed_out(Page("https://control-center.1und1.de/login"))
    assert site.looks_signed_out(Page("https://account.1und1.de/signin?goto=https://control-center.1und1.de/"))
    assert site.looks_signed_out(Page("https://CONTROL-CENTER.1UND1.DE/Sign-In/a?b=1"))
    assert not site.looks_signed_out(Page("https://control-center.1und1.de/"))
    assert not site.looks_signed_out(Page("https://control-center.1und1.de/account/documents"))


def test_record_will_not_start_on_the_sign_in_address_before_its_form_is_drawn():
    """The core's recorder asks this app's checks, and a form not drawn yet
    has no password field for its own backstop to see."""
    rec = Recorder(Page("https://control-center.1und1.de/login"),
                   is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                   is_safe_control=site.is_safe_control, provider="1&1")
    assert "not signed in yet" in rec.refusal()
    signed_in = Recorder(Page("https://control-center.1und1.de/b"),
                         is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                         is_safe_control=site.is_safe_control, provider="1&1")
    assert signed_in.refusal() is None


def _app(tmp_path, *argv):
    args = app_mod.build_parser().parse_args([*argv, "--config", str(_config(tmp_path))])
    return app_mod.App(args)


def test_the_sign_in_window_opens_the_request_address_and_says_to_record(tmp_path, capsys,
                                                                         monkeypatch):
    opened = []

    def open_signin_browser(profile, port, url, prefer_real=False, mode="auto"):
        opened.append((port, url, prefer_real))
        return "Google Chrome"
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser", open_signin_browser)
    monkeypatch.setenv(run_reporting.MARK_ENV, "0" * 32)
    app = _app(tmp_path, "--open-browser")
    del app.config["cdp_url"]
    app.cmd_open_browser()
    assert opened == [("9349", "https://control-center.1und1.de/", True)]
    said = " ".join(capsys.readouterr().out.split())
    assert "press Record steps (More, then Get help), and click your way to one document" in said
    assert "pilot" not in said.lower() and "newest few" not in said


def test_a_sign_in_window_that_never_opened_says_so_to_the_panel(tmp_path, monkeypatch):
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser",
                        lambda *a, **k: None)
    with pytest.raises(SystemExit) as stop:
        _app(tmp_path, "--open-browser").cmd_open_browser()
    assert stop.value.code == run_reporting.NOTHING_OPENED


def test_a_recording_that_saved_nothing_says_so_to_the_panel(tmp_path, monkeypatch):
    recorded = []
    monkeypatch.setattr(recorder, "record_session", lambda page, *a, **k: recorded.append(page))
    app = _app(tmp_path, "--record")
    page = Page("https://control-center.1und1.de/a", sign_out=True)
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    with pytest.raises(SystemExit) as stop:
        app.cmd_record()
    assert stop.value.code == run_reporting.NOTHING_RECORDED
    assert recorded == [page]


class RecordingStarted(Exception):
    pass


@pytest.fixture
def stop_at_recording_start(monkeypatch):
    def start(self):
        raise RecordingStarted

    monkeypatch.setattr(Recorder, "start", start)


def test_record_refuses_the_public_front_page(tmp_path, capsys, monkeypatch,
                                             stop_at_recording_start):
    page = Page("https://control-center.1und1.de/")
    app = _app(tmp_path, "--record")
    monkeypatch.setattr(app, "browser", lambda: SimpleNamespace(pages=[page]))
    with pytest.raises(SystemExit) as stop:
        app.cmd_record()
    assert stop.value.code == run_reporting.NOTHING_RECORDED
    assert "Sign in" in capsys.readouterr().out
    assert not page.asked.did("on")


def test_record_allows_a_signed_in_page_with_a_sign_in_url_in_its_query(
        tmp_path, monkeypatch, stop_at_recording_start):
    page = Page("https://control-center.1und1.de/documents?returnUrl=/login", sign_out=True)
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    with pytest.raises(RecordingStarted):
        _app(tmp_path, "--record").cmd_record()


@pytest.mark.parametrize("start_url", ["https://control-center.1und1.de/login",
                                       "https://control-center.1und1.de/account/summary"])
def test_diagnose_counts_a_sign_in_response_without_reading_its_body(
        start_url, tmp_path, monkeypatch):
    reads = []
    listeners = []

    def read_body():
        reads.append(True)
        return {"session": {}}

    class SignInPage(Page):
        def on(self, event, listener):
            if event == "response":
                listeners.append(listener)

        def remove_listener(self, event, listener):
            if event == "response":
                listeners.remove(listener)

        def wait_for_timeout(self, ms):
            self.url = "https://control-center.1und1.de/login"
            response = SimpleNamespace(url="https://control-center.1und1.de/api/session",
                                       status=200, headers={"content-type": "application/json"},
                                       request=SimpleNamespace(method="GET"), json=read_body)
            for listener in listeners:
                listener(response)

    page = SignInPage(start_url)
    app = _app(tmp_path, "--diagnose")
    monkeypatch.setattr(app, "browser", lambda: SimpleNamespace(pages=[page]))
    app.cmd_diagnose()

    assert reads == []
    report = app.requests.report()
    assert report["counts"]["provider"] == 1
    assert report["seen"][0]["shape"] == "not read"
    assert listeners == []


def test_diagnose_never_writes_the_account_holders_name(tmp_path, capsys, monkeypatch):
    """"Bill" is an ordinary word on the fixed list, so only the owner's
    name being private keeps it out."""
    cfg = _config(tmp_path)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["owner"] = "Bill Grant"
    cfg.write_text(json.dumps(data), encoding="utf-8")
    args = app_mod.build_parser().parse_args(["--diagnose", "--config", str(cfg)])
    app = app_mod.App(args)
    page = Page("https://control-center.1und1.de/a", title="Bill Grant - Banking")
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": [site._page_summary(p)]})
    app.cmd_diagnose()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    assert "Bill" not in written and "Grant" not in written
    assert json.loads(written)["on_site"] is True
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked


def test_the_survey_reads_the_open_page_and_does_nothing_on_it():
    page = Page("https://control-center.1und1.de/a/b?accountId=12345#top")
    report = site.survey(page, dwell_ms=0)
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] in ("goto", "on")], page.asked
    summary = report["pages"][0]
    assert summary["on_site"] is True
    assert "account" not in summary["url"] and "12345" not in summary["url"]
    # The fragment too, which the redactor leaves and a page may route by.
    assert summary["url"] == "https://control-center.1und1.de/a/b"
    assert {c["safe"] for c in summary["controls"]} == {True, False}
    assert report["mapped"] is False


def test_the_survey_reads_nothing_off_a_page_of_another_site():
    page = Page("https://www.elsewhere.test/private", title="Someone's page")
    summary = site.survey(page, dwell_ms=0)["pages"][0]
    assert summary["on_site"] is False
    assert summary["title"] == "" and "controls" not in summary
    assert "elsewhere" not in summary["url"]


def test_sign_in_and_challenge_checks_read_nothing_off_site():
    page = Page("https://www.elsewhere.test/", password=1, text="Enter the code")
    assert site.detect_security_challenge(page) is None
    assert site.looks_signed_out(page)
    assert not page.asked


@pytest.mark.parametrize("url", ["https://control-center.1und1.de/oauth/start?client_id=x",
                                 "https://control-center.1und1.de/authorize",
                                 "https://control-center.1und1.de/#oauth",
                                 "https://control-center.1und1.de/#/oauth2?x=1",
                                 "https://control-center.1und1.de/#authorize",
                                 "https://control-center.1und1.de/#sign-in",
                                 "https://control-center.1und1.de/#log-in?next=x",
                                 "https://control-center.1und1.de/#sign%2Din",
                                 "https://control-center.1und1.de/%6Fauth/start",
                                 "https://control-center.1und1.de/authentication",
                                 "https://control-center.1und1.de/#/mfa/verify",
                                 "https://control-center.1und1.de/#/%256Dfa/verify",
                                 "https://control-center.1und1.de/account/verifyOtp",
                                 "https://control-center.1und1.de/#/%25252525256Cogin"])
def test_an_authorization_page_is_signed_out(url):
    """An authorization page can ask for consent with a
    Sign out control beside it. Record never starts there."""
    assert site.looks_signed_out(Page(url))


@pytest.mark.parametrize("name", ["Approve documents", "Accept documents",
                                  "Agree to statements", "Consent to documents",
                                  "Acknowledge receipt of documents", "Confirm statements",
                                  "Order statements", "Mail documents",
                                  "Prepay principal and download statement",
                                  "Continue mailing documents"])
def test_a_control_that_approves_is_never_safe(name):
    assert not site.is_safe_control(name)


def test_a_document_page_whose_return_address_names_a_sign_in_is_signed_in():
    """Only the route counts, not a return address carried in its query."""
    assert not site.looks_signed_out(
        Page("https://control-center.1und1.de/#/documents%3FreturnUrl%3D%2Flogin"))


def test_a_twice_encoded_return_address_is_still_only_a_query():
    assert not site.looks_signed_out(
        Page("https://control-center.1und1.de/#/documents%253FreturnUrl%3D%2Flogin"))


def test_record_never_starts_while_the_page_asks_for_a_code():
    """An account page may still show Sign out while it asks for a code."""
    page = Page("https://control-center.1und1.de/a", text="Enter the code we sent you", sign_out=True)
    assert site.recording_refusal(page) is not None
    long = Page("https://control-center.1und1.de/a", sign_out=True,
                text="Loan summary " * 400 + "Enter the code we sent you")
    assert site.recording_refusal(long) is not None
    assert site.recording_refusal(Page("https://control-center.1und1.de/a", sign_out=True)) is None


def test_record_finds_a_code_prompt_broken_over_lines():
    page = Page("https://control-center.1und1.de/a", sign_out=True, text="Enter the\ncode we sent you")
    assert site.recording_refusal(page) is not None


def test_record_never_starts_on_a_page_it_cannot_read():
    class Unread(Page):
        def locator(self, selector):
            if selector == "body":
                raise TimeoutError("slow")
            return super().locator(selector)
    assert site.recording_refusal(Unread("https://control-center.1und1.de/a", sign_out=True)) is not None


def test_an_encoded_question_mark_in_a_path_hides_no_sign_in_step():
    assert site.looks_signed_out(Page("https://control-center.1und1.de/account%3Fflow/verifyOtp"))


@pytest.mark.parametrize("text", ["Enter your security code", "Enter your passcode",
                                  "We texted a code. Enter the 6-digit code",
                                  "Verify it's you"])
def test_record_never_starts_beside_any_wording_of_a_code_prompt(text):
    page = Page("https://control-center.1und1.de/a", text=text, sign_out=True)
    assert site.recording_refusal(page) is not None


def test_record_reads_every_frame_for_a_code_prompt():
    class Framed(Page):
        @property
        def frames(self):
            return [self, Page("https://control-center.1und1.de/frame", text="Enter the code we sent you")]
    page = Framed("https://control-center.1und1.de/a", sign_out=True)
    assert site.recording_refusal(page) is not None


def test_record_never_starts_beside_a_field_for_a_code():
    page = Page("https://control-center.1und1.de/a", sign_out=True)
    page.code_fields = 1
    assert site.recording_refusal(page) is not None


def test_record_starts_on_a_page_whose_menu_names_two_step_verification():
    page = Page("https://control-center.1und1.de/a", sign_out=True,
                text="Statements Settings Two-step verification Profile")
    assert site.recording_refusal(page) is None


def _framed(frame):
    class Framed(Page):
        @property
        def frames(self):
            return [self, frame]
    return Framed("https://control-center.1und1.de/a", sign_out=True)


def test_record_never_starts_beside_a_challenge_in_a_frame():
    page = _framed(Page("https://control-center.1und1.de/frame", text="Press and hold to confirm"))
    assert site.recording_refusal(page) is not None


def test_record_never_starts_beside_another_sites_check_frame():
    page = _framed(Page("https://www.example-captcha.com/challenge", text=""))
    assert site.recording_refusal(page) is not None


def test_record_never_reads_another_sites_frame():
    frame = Page("https://widget.example.com/chat", text="Enter the code we sent you")
    page = _framed(frame)
    assert site.recording_refusal(page) is None
    assert frame.asked == []


def test_a_hidden_code_field_is_asked_for_only_while_it_shows():
    parts = site._CODE_FIELDS.split(", ")
    assert parts and all(p.endswith(":visible") for p in parts)


def test_record_never_starts_while_the_page_asks_where_to_send_a_code():
    page = Page("https://control-center.1und1.de/a", sign_out=True,
                text="How would you like to receive your code? Text Call")
    assert site.recording_refusal(page) is not None


def test_record_never_starts_beside_a_sign_in_frame_of_the_providers_own():
    page = _framed(Page("https://control-center.1und1.de/signin", text="Email address Continue"))
    assert site.recording_refusal(page) is not None


def test_record_never_reads_a_blank_frame_inside_another_sites_frame():
    widget = Page("https://widget.example.com/chat", text="")
    child = Page("about:srcdoc", text="Enter the code we sent you")
    child.parent_frame = widget
    page = _framed(child)
    assert site.recording_refusal(page) is None
    assert child.asked == []


def test_record_starts_beside_an_ordinary_frame_of_the_providers_own():
    page = _framed(Page("https://control-center.1und1.de/help/panel", text="Questions about your account"))
    assert site.recording_refusal(page) is None


@pytest.mark.parametrize("text", ["Two-step verification Enter code", "Enter 6-digit code"])
def test_record_never_starts_at_a_bare_enter_code_prompt(text):
    page = Page("https://control-center.1und1.de/a", sign_out=True, text=text)
    assert site.recording_refusal(page) is not None


def test_record_never_starts_beside_a_password_field_in_a_frame_of_the_providers_own():
    frame = Page("https://control-center.1und1.de/help/panel", text="Questions")
    frame.password = 1
    assert site.recording_refusal(_framed(frame)) is not None


def test_record_never_starts_beside_a_password_field_in_a_blank_frame():
    child = Page("about:srcdoc", text="Please enter it again")
    child.password = 1
    child.parent_frame = Page("https://control-center.1und1.de/a", sign_out=True)
    assert site.recording_refusal(_framed(child)) is not None


@pytest.mark.parametrize("text", ["How would you like to verify your identity? Text Call",
                                  "Confirm your password to continue"])
def test_record_never_starts_at_a_verification_choice(text):
    page = Page("https://control-center.1und1.de/a", sign_out=True, text=text)
    assert site.recording_refusal(page) is not None


def test_record_never_starts_at_digits_we_sent():
    page = Page("https://control-center.1und1.de/a", sign_out=True,
                text="Type the six digits we just sent to your phone")
    assert site.recording_refusal(page) is not None


def test_a_support_frame_with_an_auth_word_in_its_query_is_no_check():
    page = _framed(Page("https://widget.example.com/help?authorization=opaque", text=""))
    assert site.recording_refusal(page) is None


def test_record_accepts_a_german_sign_out_control():
    class GermanAccount(Page):
        def get_by_role(self, role, *, name):
            return Locator(self, role, int(role == "button" and bool(name.fullmatch("Abmelden"))))

    assert site.recording_refusal(GermanAccount("https://control-center.1und1.de/account")) is None
    assert not site.is_safe_control("Documents Abmelden")


@pytest.mark.parametrize("text", ["Geben Sie den Sicherheitscode ein", "Bestätigungscode eingeben"])
def test_record_waits_at_a_german_code_prompt(text):
    page = Page("https://control-center.1und1.de/account", sign_out=True, text=text)
    assert "confirm it is you" in (site.recording_refusal(page) or "")
