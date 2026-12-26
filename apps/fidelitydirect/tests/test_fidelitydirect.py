"""Fidelity Direct sign-in, recording, and diagnostics."""
import base64
from codecs import BOM_UTF8
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import fidelitydirect_docs as app_mod
import fidelitydirect_site as site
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
    Page("https://direct.fidelity.de/a"),
    Page("https://direct.fidelity.de/", text="Willkommen"),
])
def test_login_never_says_a_session_is_signed_in(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    said = " ".join(capsys.readouterr().out.split()).lower()
    assert "once signed in, run the pilot" in said
    assert "success" not in said and "you are signed in" not in said.replace(
        "whether you are signed in", "")
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked


@pytest.mark.parametrize("page", [
    Page("https://direct.fidelity.de/a", password=1),
    Page("https://direct.fidelity.de/secure/login"),
    Page("https://direct.fidelity.de/secure/login?state=abc"),
])
def test_login_names_a_sign_in_page(page, tmp_path, capsys, monkeypatch):
    _login(tmp_path, monkeypatch, page, own=False)
    assert "shows a sign-in page" in " ".join(capsys.readouterr().out.split())
    assert not page.asked.did("goto")


def test_login_opens_the_sign_in_page_only_in_a_tab_it_opened(tmp_path, capsys, monkeypatch):
    page = Page("about:blank")
    _login(tmp_path, monkeypatch, page, own=True)
    assert page.asked.did("goto") == [("goto", "https://direct.fidelity.de/secure/login")]


def test_login_never_moves_a_tab_of_the_persons(tmp_path, capsys, monkeypatch):
    page = Page("https://www.elsewhere.test/")
    _login(tmp_path, monkeypatch, page, own=False)
    assert not page.asked.did("goto")
    assert "no tab is on direct.fidelity.de" in " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("text", ["Gib den Code ein, den wir dir geschickt haben",
                                  "Enter the code we sent you"])
def test_login_names_a_check(text, tmp_path, capsys, monkeypatch):
    page = Page("https://direct.fidelity.de/a", text=text)
    _login(tmp_path, monkeypatch, page, own=False)
    assert "Security challenge detected" in capsys.readouterr().out


def test_an_ordinary_page_that_names_security_is_no_check():
    """A settings menu may name the second factor. Only a prompt counts."""
    page = Page("https://direct.fidelity.de/a",
                text="Einstellungen Sicherheit Zwei-Faktor-Authentifizierung Postfach")
    assert site.detect_security_challenge(page) is None


def test_a_password_field_or_an_unreadable_page_is_signed_out():
    assert site.looks_signed_out(Page("https://direct.fidelity.de/a", password=1))
    assert not site.looks_signed_out(Page("https://direct.fidelity.de/a"))

    class Broken(Page):
        def locator(self, selector):
            raise RuntimeError("gone")
    assert site.looks_signed_out(Broken("https://direct.fidelity.de/a"))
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
    assert site.looks_signed_out(Page("https://direct.fidelity.de/secure/login?next=documents"))
    assert not site.looks_signed_out(Page("https://direct.fidelity.de/secure/documents"))


@pytest.mark.parametrize("url", [
    "http://direct.fidelity.de/",
    "https://direct.fidelity.de.example/",
    "https://other.direct.fidelity.de/",
    "https://fidelity.de/",
    "https://www.fidelity.com/",
    "https://direct.fidelity.de@evil.test/",
])
def test_foreign_origins_are_refused(url):
    assert not site.is_safe_url(url)


def test_record_will_not_start_on_the_sign_in_page():
    """The core's recorder asks this app's checks, even when the page has
    no password field for its own backstop to see."""
    rec = Recorder(Page("https://direct.fidelity.de/secure/login?state=abc"),
                   is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                   is_safe_control=site.is_safe_control, provider="Fidelity Direct")
    assert "not signed in yet" in rec.refusal()
    signed_in = Recorder(Page("https://direct.fidelity.de/broker/a"),
                         is_safe_url=site.is_safe_url, looks_signed_out=site.looks_signed_out,
                         is_safe_control=site.is_safe_control, provider="Fidelity Direct")
    assert signed_in.refusal() is None


def _app(tmp_path, *argv):
    args = app_mod.build_parser().parse_args([*argv, "--config", str(_config(tmp_path))])
    return app_mod.App(args)


def test_the_sign_in_window_opens_the_request_address_and_says_to_pilot(tmp_path, capsys,
                                                                         monkeypatch):
    opened = []

    def open_signin_browser(profile, port, url, prefer_real=False, mode="auto"):
        opened.append((port, url, prefer_real))
        return "Google Chrome"
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser", open_signin_browser)
    monkeypatch.setenv(run_reporting.MARK_ENV, "0" * 32)
    app = _app(tmp_path, "--open-browser")
    app.config["cdp_url"] = "http://127.0.0.1:9336"
    app.cmd_open_browser()
    assert opened == [("9336", "https://direct.fidelity.de/secure/login", True)]
    said = " ".join(capsys.readouterr().out.split())
    assert "Try the newest few first" in said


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
    monkeypatch.setattr(app_mod.App, "page", lambda self: Page("https://direct.fidelity.de/a"))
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
    page = Page("https://direct.fidelity.de/a", title="Bill Grant - Broker")
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": [site._page_summary(p)]})
    monkeypatch.setattr(site, "collect_documents", lambda *args, **kwargs: [])
    app.cmd_diagnose()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    assert "Bill" not in written and "Grant" not in written
    assert json.loads(written)["on_site"] is True
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] == "goto"], page.asked


def test_the_survey_reads_the_open_page_and_does_nothing_on_it():
    page = Page("https://direct.fidelity.de/a/b?portfolioId=12345#top")
    report = site.survey(page, dwell_ms=0)
    assert not [a for a in page.asked if a[0] in PRESSES or a[0] in ("goto", "on")], page.asked
    summary = report["pages"][0]
    assert summary["on_site"] is True
    assert "portfolio" not in summary["url"] and "12345" not in summary["url"]
    # The fragment too, which the redactor leaves and a page may route by.
    assert summary["url"] == "https://direct.fidelity.de/a/b"
    assert {c["safe"] for c in summary["controls"]} == {True, False}
    assert report["mapped"] is True


def test_the_survey_reads_nothing_off_a_page_of_another_site():
    page = Page("https://www.elsewhere.test/private", title="Someone's page")
    summary = site.survey(page, dwell_ms=0)["pages"][0]
    assert summary["on_site"] is False
    assert summary["title"] == "" and "controls" not in summary
    assert "elsewhere" not in summary["url"]


def entry(identifier, day="2023-02-01"):
    return {"documentId": identifier, "accountId": "test/account+1",
            "documentName": "Depotauszug", "date": day}


def test_discovery_uses_the_unlimited_endpoint_and_keeps_same_title_documents(tmp_path, monkeypatch):
    docs = [entry("one"), entry("two"), entry("three", "2024-02-01")]
    page = Page("https://direct.fidelity.de/secure/postfach?datePeriod=halfYear")
    app = _app(tmp_path, "--year", "2023", "--discover")
    monkeypatch.setattr(app, "_on_its_site", lambda: page)

    def evaluate(tab, js, arg):
        assert tab is page
        assert arg["url"] == site.API_BASE + "/search"
        assert arg["origin"] == site.BASE
        assert "credentials: 'include'" in js and "redirect: 'error'" in js
        return {"status": 200, "json": {"documents": docs},
                "paging": {"link": False, "total": False}}

    monkeypatch.setattr(site.intake, "evaluate", evaluate)
    assert app.cmd_discover() == 2
    assert {d.document_id for d in app._select()} == {"one", "two"}
    assert app.cmd_discover() == 0


@pytest.mark.parametrize("body", [{}, {"documents": [{}]}, {"documents": [entry("one", "bad")]}])
def test_an_incomplete_list_is_not_reported_as_empty(monkeypatch, body):
    monkeypatch.setattr(site, "_get_json", lambda *args: body)
    with pytest.raises(site.MailboxUnread):
        site.collect_documents(None)


def test_an_empty_mailbox_is_valid(monkeypatch):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"documents": []})
    assert site.collect_documents(None) == []


@pytest.mark.parametrize("prefix", [b"", BOM_UTF8])
def test_download_uses_document_id_and_passive_account_flag(monkeypatch, tmp_path, prefix):
    page = Page("https://direct.fidelity.de/secure/postfach")
    pdf = b"%PDF-1.7\nSynthetic test bytes"

    def evaluate(tab, js, arg):
        assert tab is page
        assert arg["url"] == site.API_BASE + "/download?id=id%26x&isPassive=true"
        return {"status": 200, "json": {"data": base64.b64encode(prefix + pdf).decode()}}

    monkeypatch.setattr(site.intake, "evaluate", evaluate)
    target = tmp_path / "test.pdf"
    assert site.download_document(page, "id&x", True, target)
    assert target.read_bytes() == pdf


@pytest.mark.parametrize("data", [None, "not base64", "PGh0bWw+"])
def test_a_non_pdf_is_never_written(monkeypatch, tmp_path, data):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"data": data})
    target = tmp_path / "test.pdf"
    assert not site.download_document(None, "doc", False, target)
    assert not target.exists()


@pytest.mark.parametrize("url", ["https://example.test", "https://direct.fidelity.de/secure/login"])
def test_requests_are_refused_outside_a_signed_in_provider_tab(monkeypatch, url):
    def should_not_evaluate(*args):
        pytest.fail("A request was made from an unsafe tab")

    monkeypatch.setattr(site.intake, "evaluate", should_not_evaluate)
    with pytest.raises(site.SessionExpired):
        site.collect_documents(Page(url))


def test_same_document_id_in_two_accounts_keeps_distinct_records():
    first = app_mod.Document(account="one", document_id="id")
    second = app_mod.Document(account="two", document_id="id")
    assert first.key != second.key


def test_the_download_is_decoded_through_its_intake_limit(monkeypatch, tmp_path):
    """The base64 PDF in the answer is held to the intake limit before it is
    decoded, and nothing is written when it is over."""
    pdf = b"%PDF-1.7\n" + b"x" * 4000
    monkeypatch.setattr(site, "_get_json",
                        lambda *args: {"data": base64.b64encode(pdf).decode()})
    monkeypatch.setattr(site.intake, "DOCUMENT_BYTES", 1000)
    target = tmp_path / "test.pdf"
    with pytest.raises(site.intake.TooLarge):
        site.download_document(None, "doc", False, target)
    assert not target.exists()


@pytest.mark.parametrize("url", [
    "https://evil.test/api/account-mailbox/search",
    "https://direct.fidelity.de.evil.test/api/account-mailbox/search",
    "http://xapi.direct.fidelity.de/api/account-mailbox/search",
])
def test_a_request_goes_only_to_the_mailbox_api_host(monkeypatch, url):
    def should_not_evaluate(*args):
        pytest.fail("A request was made to another host")

    monkeypatch.setattr(site.intake, "evaluate", should_not_evaluate)
    with pytest.raises(site.MailboxUnread):
        site._get_json(Page("https://direct.fidelity.de/secure/postfach"), url)


def test_the_api_host_is_its_own_and_no_other():
    assert site.is_api_url(site.API_BASE + "/search")
    assert site.is_api_url(site.SESSION_URL)
    assert not site.is_api_url("https://direct.fidelity.de/api/account-mailbox/search")
    assert not site.is_api_url("https://xapi.direct.fidelity.de.example/api")


def test_a_second_document_of_one_name_is_told_apart_as_rename_tells_it(monkeypatch, tmp_path):
    """The download hands unique_path what the core's Rename reads back
    (renaming.told_apart_by), so a Rename after it offers nothing."""
    from paperpull_core.renaming import told_apart_by
    app = _app(tmp_path, "--all")
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(site, "passive_accounts", lambda page: set())
    pdf = b"%PDF-1.4\n" + b"0" * 3000

    def download_document(page, document_id, is_passive, out_path):
        out_path.write_bytes(pdf)
        return True
    monkeypatch.setattr(site, "download_document", download_document)
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda path, n: type("R", (), {"ok": True, "size_bytes": 3009,
                                                       "page_count": 1})())
    names = []
    for ident in ("AB12CD34EF", "ZZ98YY76XX"):
        doc = app_mod.Document(title="Depotauszug", category="Statement",
                               summary="Depotauszug", date="2023-02-01",
                               account="test/account+1", document_id=ident)
        filename = app_mod.build_pdf_filename(doc.date, doc.summary, "", record=doc)
        app.download_one(None, doc, filename)
        names.append(Path(doc.pdf_path).name)
    assert names[0] == filename
    assert names[1] == filename[:-len(".pdf")] + " " + told_apart_by(
        {"document_id": "ZZ98YY76XX"}) + ".pdf"


def test_the_sign_in_window_falls_back_to_its_own_port(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(app_mod.browser_launcher, "open_signin_browser",
                        lambda profile, port, url, **k: opened.append(port) or "Chromium")
    app = _app(tmp_path, "--open-browser")
    app.config["cdp_url"] = ""
    app.cmd_open_browser()
    assert opened == ["9336"]
    example = json.loads((Path(app_mod.__file__).parent / "config.example.json")
                         .read_text(encoding="utf-8"))
    assert example["cdp_url"] == "http://127.0.0.1:9336"


@pytest.mark.parametrize("accounts", [None, ["x"], [{"accountType": "PASSIV"}]])
def test_an_account_list_it_cannot_read_stops_before_any_download(monkeypatch, tmp_path, accounts):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"accounts": accounts})
    with pytest.raises(site.MailboxUnread):
        site.passive_accounts(None)
    app = _app(tmp_path, "--all")
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(site, "download_document",
                        lambda *a: pytest.fail("downloaded without the account types"))
    doc = app_mod.Document(title="Depotauszug", category="Statement", summary="Depotauszug",
                           date="2023-02-01", account="A1", document_id="D1")
    with pytest.raises(SystemExit):
        app.download_one(None, doc, "x.pdf")


def test_a_passive_account_is_matched_as_its_document_record_spaces_it(monkeypatch):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"accounts": [
        {"accountId": " DE 12  34 ", "accountType": "PASSIV"},
        {"accountId": "OTHER", "accountType": "AKTIV"}]})
    assert site.passive_accounts(None) == {"DE 12 34"}


@pytest.mark.parametrize("url, cut", [
    (site.SESSION_URL, True),
    (site.API_BASE + "/search", False),
    (site.API_BASE + "/download", False),
])
def test_only_the_session_answer_is_cut_to_its_accounts(monkeypatch, url, cut):
    asked = []

    def evaluate(tab, js, arg):
        asked.append(arg["accountsOnly"])
        return {"status": 200, "json": {"accounts": [], "documents": []},
                "paging": {"link": False, "total": False}}
    monkeypatch.setattr(site.intake, "evaluate", evaluate)
    site._get_json(Page("https://direct.fidelity.de/secure/postfach"), url,
                   {"id": "x"} if url.endswith("download") else None)
    assert asked == [cut]


# -- a list that may be one page of more ---------------------------------------

@pytest.mark.parametrize("extra", [
    {"totalCount": 2}, {"total": 5}, {"totalElements": 3}, {"count": 9},
    {"numberOfElements": 2}, {"totalPages": 2},
    {"hasMore": True}, {"hasNext": True}, {"hasNextPage": True}, {"last": False},
    {"nextCursor": "c2"}, {"next": "/api/account-mailbox/search?page=2"},
    {"page": 0}, {"pageable": {"pageNumber": 0}}, {"size": 50},
    {"totalCount": "many"}, {"hasMore": "yes"},
    {"nextPageToken": "t2"}, {"offset": 0}, {"pageSize": 50}, {"next_page_token": "t2"},
    {"continuationToken": "c"}, {"scrollId": "s"}, {"limit": 100}, {"after": "x"},
    {"resultCount": 1}, {"isLastPage": False},
])
def test_a_list_that_may_be_one_page_of_more_stops(monkeypatch, extra):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"documents": [entry("one")], **extra})
    with pytest.raises(site.MailboxUnread):
        site.collect_documents(None)


@pytest.mark.parametrize("extra", [
    {}, {"totalCount": 1}, {"total": 1}, {"hasMore": False}, {"last": True},
    {"totalPages": 1}, {"totalCount": None},
    {"status": "OK"}, {"timestamp": "2026-12-07T10:00:00Z"}, {"somethingNew": 1},
    {"status": "OK", "timestamp": 1765101600},
])
def test_a_list_that_says_it_is_whole_is_read(monkeypatch, extra):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"documents": [entry("one")], **extra})
    assert [d["document_id"] for d in site.collect_documents(None)] == ["one"]


def test_a_total_counts_rows_before_the_date_scope(monkeypatch):
    """A total says what the answer holds, so the rows a scope leaves out
    still count toward it."""
    monkeypatch.setattr(site, "_get_json", lambda *args: {
        "documents": [entry("one"), entry("two", "2020-01-01")], "totalCount": 2})
    assert len(site.collect_documents(None, keep=lambda day: day >= "2023")) == 1


ANSWER = {"documents": [{**entry("one"), "isRead": True}, {**entry("two"), "isRead": False},
                        entry("three")],
          "nextCursor": "c2"}


def test_diagnose_writes_the_answers_key_names_as_shapes_and_counts_read_fields(
        tmp_path, monkeypatch):
    app = _app(tmp_path, "--diagnose")
    page = Page("https://direct.fidelity.de/secure/postfach")
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": []})
    monkeypatch.setattr(site, "_get_json", lambda *args: ANSWER)
    app.cmd_diagnose()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(
        encoding="utf-8")
    info = json.loads(written)
    assert info["collected"] == 0 and info["collect_error"]
    # Shaped by the core's rule, so a name made of words on its fixed list
    # (isRead, documentId) stays readable and any other is its shape.
    from paperpull_core.words import shape_label, words_for
    words = words_for("Fidelity Direct", site)
    assert info["answer_keys"][0] == shape_label("documents", words)
    assert len(info["answer_keys"]) == 2 and set(info["answer_keys"][1]) <= {"a", "9"}
    assert len(info["row_fields"]) == 5 and "isRead" in info["row_fields"]
    assert "nextCursor" not in written and "Cursor" not in written
    assert info["read_field"] == {"rows_have_one": True, "rows_with_one": 2, "rows": 3}


def test_diagnose_says_no_read_field_when_the_rows_carry_none(tmp_path, monkeypatch):
    app = _app(tmp_path, "--diagnose")
    monkeypatch.setattr(app_mod.App, "page",
                        lambda self: Page("https://direct.fidelity.de/secure/postfach"))
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": []})
    monkeypatch.setattr(site, "_get_json", lambda *args: {"documents": [entry("one")]})
    app.cmd_diagnose()
    info = json.loads((tmp_path / "out" / "Diagnostics" / "diagnose-documents.json")
                      .read_text(encoding="utf-8"))
    assert info["collected"] == 1
    assert info["read_field"] == {"rows_have_one": False, "rows_with_one": 0, "rows": 1}


def test_a_discover_that_stops_on_a_page_writes_the_key_names_as_shapes(tmp_path, monkeypatch):
    app = _app(tmp_path, "--discover")
    page = Page("https://direct.fidelity.de/secure/postfach")
    app._work_page = None
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(site, "_get_json", lambda *args: ANSWER)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    files = list((tmp_path / "out" / "Diagnostics").glob("*.json"))
    assert files
    text = "\n".join(f.read_text(encoding="utf-8") for f in files)
    assert "nextCursor" not in text and "Cursor" not in text
    extra = json.loads(files[0].read_text(encoding="utf-8"))["extra"]
    assert len(extra["answer_keys"]) == 2
    assert extra["read_field"]["rows_with_one"] == 2


def test_the_example_config_names_only_kinds_the_rules_give():
    example = json.loads((Path(app_mod.__file__).parent / "config.example.json")
                         .read_text(encoding="utf-8"))
    assert example["document_types"] == ["Statement", "Tax Document", "Other Document"]


def test_a_key_that_does_not_stop_the_list_is_still_named_as_its_shape(tmp_path, monkeypatch):
    app = _app(tmp_path, "--diagnose")
    monkeypatch.setattr(app_mod.App, "page",
                        lambda self: Page("https://direct.fidelity.de/secure/postfach"))
    monkeypatch.setattr(site, "survey", lambda p, dwell_ms=0: {"pages": []})
    monkeypatch.setattr(site, "_get_json", lambda *args: {
        "documents": [entry("one")], "zqxStamp": "2026-12-07"})
    app.cmd_diagnose()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(
        encoding="utf-8")
    info = json.loads(written)
    assert info["collected"] == 1
    assert len(info["answer_keys"]) == 2 and "zqxStamp" not in written
    assert "2026-12-07" not in written
    assert set(app._answer_extra()["answer_keys"]) and len(app._answer_extra()["answer_keys"]) == 2


# -- paging said inside another object, or in a header -------------------------

@pytest.mark.parametrize("extra", [
    {"pagination": {"page": 0, "totalPages": 5}},
    {"paging": {"next": "/x"}},
    {"meta": {"total": 500}},
    {"_links": {"next": {"href": "/x"}}},
    {"links": {"next": "/x"}},
    {"result": {"hasMore": True}},
    {"result": [{"hasMore": True}]},
    {"meta": {"cursor": "c2"}},
    {"meta": {"last": False}},
    {"meta": {"itemCount": 7}},
])
def test_paging_said_one_level_inside_another_key_stops(monkeypatch, extra):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"documents": [entry("one")], **extra})
    with pytest.raises(site.MailboxUnread):
        site.collect_documents(None)


@pytest.mark.parametrize("extra", [
    {"meta": {"total": 1, "status": "OK"}},
    {"result": {"hasMore": False}},
    {"info": [{"code": "A1"}]},
    {"accounts": [{"accountId": "A1"}]},
    {"accountId": "A1"},
    {"discount": 0},
    {"unreadCount": 4},
    {"meta": {"unreadCount": 4}},
])
def test_a_key_that_only_holds_count_inside_a_word_is_read(monkeypatch, extra):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"documents": [entry("one")], **extra})
    assert [d["document_id"] for d in site.collect_documents(None)] == ["one"]


@pytest.mark.parametrize("extra", [{"itemCount": 3}, {"resultCount": 1}, {"count": 2}])
def test_a_count_as_a_word_of_its_own_stops(monkeypatch, extra):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"documents": [entry("one")], **extra})
    with pytest.raises(site.MailboxUnread):
        site.collect_documents(None)


@pytest.mark.parametrize("headers, stops", [
    ({"link": False, "total": False}, False),
    ({"link": True, "total": False}, True),
    ({"link": False, "total": True}, True),
])
def test_a_paging_header_on_the_list_stops_it(monkeypatch, headers, stops):
    page = Page("https://direct.fidelity.de/secure/postfach")
    monkeypatch.setattr(site.intake, "evaluate", lambda tab, js, arg: {
        "status": 200, "json": {"documents": [entry("one")]}, "paging": headers})
    if stops:
        with pytest.raises(site.MailboxUnread):
            site.collect_documents(page)
    else:
        assert len(site.collect_documents(page)) == 1


def test_a_list_answer_that_says_nothing_of_its_headers_stops(monkeypatch):
    page = Page("https://direct.fidelity.de/secure/postfach")
    monkeypatch.setattr(site.intake, "evaluate", lambda tab, js, arg: {
        "status": 200, "json": {"documents": [entry("one")]}})
    with pytest.raises(site.MailboxUnread):
        site.collect_documents(page)


# -- a timestamp or a linked account is not a page -------------------------------

@pytest.mark.parametrize("extra", [
    {"lastUpdated": "2031-01-01T00:00:00Z"},
    {"lastLogin": "2031-01-01"},
    {"last_modified": "2031-01-01"},
    {"meta": {"lastUpdated": "2031-01-01"}},
    {"linkedAccount": "A1"},
    {"linkedAccounts": [{"accountId": "A1"}]},
])
def test_a_timestamp_or_a_linked_account_does_not_stop_the_list(monkeypatch, extra):
    """A key that only has "last" or "link" inside a word of another sense,
    lastUpdated, lastLogin or linkedAccount, is no paging (#285 record)."""
    monkeypatch.setattr(site, "_get_json", lambda *args: {"documents": [entry("one")], **extra})
    assert [d["document_id"] for d in site.collect_documents(None)] == ["one"]


@pytest.mark.parametrize("key", ["last", "isLast", "lastPage", "last_page", "lastCursor",
                                 "lastUpdatedPage", "lastupdated", "links", "_links",
                                 "nextLink", "linkNext", "linkedNext", "pageLink"])
def test_last_and_link_that_may_name_a_page_still_stop(monkeypatch, key):
    monkeypatch.setattr(site, "_get_json", lambda *args: {"documents": [entry("one")],
                                                         "meta": {key: "x"}})
    with pytest.raises(site.MailboxUnread):
        site.collect_documents(None)


@pytest.mark.parametrize("key", ["lastSeenId", "last_seen_id", "lastSeenKey", "lastAccessedKey",
                                 "lastActivityId", "lastViewedId", "lastUpdatedId",
                                 "lastLoginToken", "lastModifiedMarker", "lastSyncedCursor",
                                 "skip", "$skip", "startIndex", "marker", "since", "seek"])
def test_a_cursor_after_a_time_word_and_other_paging_names_stop(monkeypatch, key):
    """A last-seen id or key can be where the next page starts, and skip,
    startIndex, marker, since and seek can each name a next page."""
    for answer in ({"documents": [entry("one")], key: "x"},
                   {"documents": [entry("one")], "meta": {key: "x"}}):
        monkeypatch.setattr(site, "_get_json", lambda *args, a=answer: a)
        with pytest.raises(site.MailboxUnread):
            site.collect_documents(None)
