"""Scalable Capital's own main against a made-up mailbox, in a browser (#170).

Each run goes through the app's main as the panel starts it, with its real
stores, index and files and a made-up config and output folder. The page is
Playwright's own Chromium on de.scalable.capital, every request answered by
standin_mailbox and every name resolved to nowhere, so the page's own list
call runs as the recording showed it and the app hears it, and the file of
each document is asked for from inside the page.

What is held here, all from the recording and the plan on #170. A document
the mailbox shows as read is saved, an unread one is never asked for and is
said as waiting, and a row that does not say is not asked for either. The
mailbox is whole only as the recording showed it. A file is asked for only
on the mailbox's own host, with no redirect followed, within the size limit,
and filed only when it prints its own day. Every id, path and date is
invented.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import scalable_docs as docs
import scalable_site as site
from paperpull_core import intake
from paperpull_core import storage as core_storage
from paperpull_core import testkit
from paperpull_core.run_reporting import ListNotRead
from standin_mailbox import (ACCOUNT_ID, ARGS, CHECK, MAILBOX, ORIGIN, OTHER_PORTFOLIO,
                             OVERVIEW, SIGN_IN,
                             Mailbox, doc, pdf_for)

pw_api = pytest.importorskip("playwright.sync_api")

APP = Path(__file__).resolve().parents[1]
# Words that may never leave a run, the ids, paths, the account's id and an
# unread document's name.
SECRET_NAME = "Zwetschgenkuchen_Abrechnung.pdf"


@pytest.fixture(scope="module")
def chromium():
    with pw_api.sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(headless=True, args=ARGS)
        except Exception as e:
            pytest.skip("no browser to drive: %s" % e)
        try:
            yield browser
        finally:
            browser.close()


class Home:
    def __init__(self, chromium, tmp_path, monkeypatch, capsys):
        self.box = Mailbox()
        self.chromium = chromium
        self.capsys = capsys
        self.out = tmp_path / "out"
        self.config = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
        self.config.update({"owner": "Dana Example", "output_dir": str(self.out),
                            "profile_dir": str(tmp_path / "profile"),
                            "cdp_url": "http://127.0.0.1:9", "delay_min_seconds": 0,
                            "delay_max_seconds": 0, "default_start_date": ""})
        self.cfg = tmp_path / "config.json"
        self.write_config()
        for name in ("_FILENAME_PATTERN", "_PATTERN_OWNER", "_FILENAME_OWNER"):
            monkeypatch.setattr(core_storage, name, getattr(core_storage, name))
        self.context = self.chromium.new_context()
        self.context.route("**/*", self.box.answer)
        self.page = self.context.new_page()
        monkeypatch.setattr(docs.App, "page", lambda app: self.page)
        monkeypatch.setattr(docs.App, "_on_its_site", lambda app: self.page)
        monkeypatch.setattr(docs.App, "browser", lambda app: self.context)
        monkeypatch.setattr(docs.App, "close", lambda app: None)
        monkeypatch.setattr("time.sleep", lambda *_a, **_kw: None)
        monkeypatch.setattr(site, "HEAR_MS", 8000, raising=False)

    def write_config(self):
        self.cfg.write_text(json.dumps(self.config), encoding="utf-8")

    def open(self, url=ORIGIN + MAILBOX):
        self.page.goto(url)
        if url.endswith(MAILBOX):
            self.page.wait_for_function("window.__listed === true", timeout=10000)
        self.box.requests = []

    def run(self, *flags):
        """The app's main and what it said, each run as a process of its own
        with no mailbox kept from the run before."""
        self.capsys.readouterr()
        getattr(site, "forget", lambda: None)()
        code = docs.main(["--config", str(self.cfg), *flags])
        return code, " ".join(self.capsys.readouterr().out.split())

    def run_all(self, *flags):
        return self.run("--all", "--yes", *flags)

    def stops(self, *flags):
        self.capsys.readouterr()
        getattr(site, "forget", lambda: None)()
        with pytest.raises(SystemExit) as stop:
            docs.main(["--config", str(self.cfg), *flags])
        return stop.value, " ".join(self.capsys.readouterr().out.split())

    def store(self, name: str) -> dict:
        path = self.out / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def filed(self) -> list:
        """The id each filed PDF carries, by its bytes, never its name."""
        found = []
        for p in self.out.rglob("*.pdf"):
            if "Manual Review" in p.parts:
                continue
            found.append(p.read_bytes().split(b"Dokument ", 1)[1].split(b")", 1)[0].decode())
        return sorted(found)

    def in_review(self) -> list:
        return sorted(p.name for p in (self.out / "Manual Review").glob("*.pdf"))

    def listed_whole(self) -> bool:
        return self.store("last-listing.json").get("complete") is True

    def failure_files(self) -> list:
        folder = self.out / "Diagnostics"
        return sorted(folder.glob("failure-*.json")) if folder.exists() else []

    def nothing_private(self, said, private) -> None:
        texts = [said]
        for folder in (self.out / "Diagnostics", self.out / "logs", self.out / "Logs"):
            if folder.exists():
                texts += [p.read_text(encoding="utf-8", errors="replace")
                          for p in folder.rglob("*") if p.is_file()]
        for text in texts:
            for word in private:
                assert word not in text, word


@pytest.fixture
def home(chromium, tmp_path, monkeypatch, capsys):
    home = Home(chromium, tmp_path, monkeypatch, capsys)
    try:
        yield home
    finally:
        home.context.close()


def no_mutation(home) -> None:
    """Every POST is the page's own list call. Nothing that marks a document
    read was ever sent, and nothing else was asked of any other host."""
    for ops in home.box.posts():
        assert ops and all(op in ("personIdentity", "GetMailbox", "getRetirementProducts")
                           for op in ops), ops
    assert all(h == "de.scalable.capital" for m, h, p, o in home.box.requests)


# -- read and unread ---------------------------------------------------------------

def test_read_documents_are_saved_and_unread_ones_are_never_asked_for(home):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02"),
                     doc("U-0009", "2031-03-09", read=False, name=SECRET_NAME),
                     doc("U-0008", "2031-01-08", read=False)]
    home.open()
    code, said = home.run_all()
    assert code == 0
    assert home.filed() == ["D-0002", "D-0003"]
    assert sorted(home.box.asked_files()) == ["D-0002", "D-0003"]
    assert "2 document(s) are unread in your Scalable Capital mailbox" in said
    assert "never opens or fetches an unread document" in said
    assert home.listed_whole()
    assert home.failure_files() == []
    no_mutation(home)
    home.nothing_private(said, ["U-0009", "D-0002", SECRET_NAME, ACCOUNT_ID, "/standin/"])
    # The mailbox was reloaded once, and its list heard, never asked for.
    assert sum(1 for ops in home.box.posts() if "GetMailbox" in ops) == 1


def test_a_second_run_takes_nothing_again_and_a_document_read_since_is_saved(home):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("U-0009", "2031-03-09", read=False)]
    home.open()
    home.run_all()
    assert home.filed() == ["D-0003"]
    home.box.docs[1]["read"] = True
    home.box.requests = []
    code, said = home.run_all()
    assert code == 0
    assert home.filed() == ["D-0003", "U-0009"]
    assert home.box.asked_files() == ["U-0009"]
    assert "are unread" not in said


@pytest.mark.parametrize("flag", ["true", 1, 0, None, "absent", {"value": True}])
def test_a_row_whose_read_field_is_no_boolean_is_never_asked_for(home, flag):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("Q-0005", "2031-03-05", read=flag)]
    home.open()
    code, said = home.run_all()
    assert code == 0
    assert home.box.asked_files() == ["D-0003"]
    assert "1 document(s) were not taken, since the mailbox does not say whether they are read" in said
    assert "are unread" not in said


def test_a_document_unread_again_by_the_time_it_is_taken_is_not_asked_for(home):
    """A Pilot lists two, and before a Resume takes the rest the mailbox
    shows one of them as unread. The Resume hears the mailbox again and
    leaves it."""
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02")]
    home.config["pilot_count"] = 1
    home.write_config()
    home.open()
    home.run("--pilot")
    assert home.filed() == ["D-0003"]
    home.box.docs[1]["read"] = False
    home.box.requests = []
    code, said = home.run("--resume")
    assert home.box.asked_files() == []
    assert "now shows this document as unread, so it was not opened" in said
    assert home.filed() == ["D-0003"]
    no_mutation(home)


def test_a_pilot_takes_the_newest_read_documents_and_never_counts_an_unread_one(home):
    home.box.docs = [doc("U-0009", "2031-09-09", read=False), doc("D-0003", "2031-03-03"),
                     doc("D-0002", "2031-02-02"), doc("D-0001", "2031-01-01")]
    home.config["pilot_count"] = 2
    home.write_config()
    home.open()
    home.run("--pilot")
    assert home.filed() == ["D-0002", "D-0003"]
    assert "U-0009" not in home.box.asked_files()


def test_another_portfolios_document_is_not_taken(home):
    home.box.docs = [doc("D-0003", "2031-03-03"),
                     doc("X-0004", "2031-03-04", portfolio=OTHER_PORTFOLIO)]
    home.open()
    code, said = home.run_all()
    assert home.box.asked_files() == ["D-0003"]
    assert "1 document(s) name a portfolio the mailbox's account does not list" in said


def test_a_document_with_no_portfolio_belongs_to_the_account(home):
    home.box.docs = [doc("D-0003", "2031-03-03", portfolio="")]
    home.open()
    home.run_all()
    assert home.filed() == ["D-0003"]


def test_a_mailbox_where_no_document_names_the_accounts_own_portfolio_stops(home):
    """The portfolio match is the app's own reading, not seen with real
    values. When every document naming a portfolio names another one, the
    run stops with a failure file and is never a clean, whole, empty run."""
    home.box.docs = [doc("X-0003", "2031-03-03", portfolio=OTHER_PORTFOLIO),
                     doc("X-0004", "2031-03-04", portfolio=OTHER_PORTFOLIO),
                     doc("N-0005", "2031-03-05", portfolio="")]
    home.open()
    stop, said = home.stops("--discover")
    assert "none of the 2 document(s) naming a portfolio names one of the account's own" in said
    assert not home.listed_whole()
    assert home.store("discovery.json") == {}
    assert home.box.asked_files() == []
    assert len(home.failure_files()) == 1
    home.nothing_private(said, [ACCOUNT_ID, OTHER_PORTFOLIO, "X-0003", "/standin/"])


# -- a mailbox that is not whole -------------------------------------------------

@pytest.mark.parametrize("extra", [{"nextCursor": "c2"}, {"hasMore": True}, {"totalCount": 400}])
def test_a_mailbox_that_may_page_stops_and_is_never_called_whole(home, extra):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.box_extra = extra
    home.open()
    stop, said = home.stops("--discover")
    assert "may page it" in said
    assert not home.listed_whole()
    assert home.store("discovery.json") == {}
    assert home.box.asked_files() == []
    assert len(home.failure_files()) == 1
    home.nothing_private(said, [ACCOUNT_ID, "D-0003", "/standin/"])


@pytest.mark.parametrize("item, words", [
    ({"errors": [{"message": "boom"}], "data": None}, "answered with an error"),
    ({"data": {"account": {"id": "A"}}}, "held no list of documents"),
    ({"data": {"documentMailbox": {"documents": []}, "account": {}}}, "named no account"),
])
def test_a_mailbox_answer_not_as_recorded_stops(home, item, words):
    home.box.answer_override = item
    home.open()
    stop, said = home.stops("--discover")
    assert words in said
    assert not home.listed_whole()


def test_a_row_with_a_date_it_cannot_read_stops_the_listing(home):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0004", "03.04.2031")]
    home.open()
    stop, said = home.stops("--discover")
    assert "a date this app does not read" in said
    assert not home.listed_whole()


def test_a_mailbox_refused_says_sign_in(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.open()
    home.box.refuse_list = 401
    stop, said = home.stops("--discover")
    assert "the session has ended" in said
    assert not home.listed_whole()


def test_a_tab_off_the_mailbox_with_no_mailbox_link_is_not_moved_and_nothing_is_asked(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.nav = []
    home.open(ORIGIN + "/standin/overview")
    stop, said = home.stops("--discover")
    assert "not on your mailbox" in said
    assert home.box.requests == []


def test_a_sign_in_page_asks_for_nothing(home):
    home.open(SIGN_IN)
    stop, said = home.stops("--discover")
    assert "signed you out" in said
    assert [p for m, h, p, o in home.box.requests] == []
    assert not home.listed_whole()


# -- a document's file ------------------------------------------------------------

@pytest.mark.parametrize("path", ["https://evil.example/standin/download/D-0004",
                                  "https://secure.scalable.capital/standin/download/D-0004",
                                  "http://de.scalable.capital/standin/download/D-0004",
                                  "//evil.example/x.pdf"])
def test_a_file_off_the_mailboxs_own_host_is_never_asked_for(home, path):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0004", "2031-03-04", path=path)]
    home.open()
    code, said = home.run_all()
    assert home.box.asked_files() == ["D-0003"]
    assert "not on the mailbox's own address" in said
    assert home.filed() == ["D-0003"]
    assert all(h == "de.scalable.capital" for m, h, p, o in home.box.requests)


def test_a_redirected_file_is_not_followed_and_fails_alone(home):
    home.box.docs = [doc("D-0004", "2031-03-04"), doc("D-0003", "2031-03-03")]
    home.box.files["D-0004"] = (302, "text/html", "", {"Location": "https://evil.example/x.pdf"})
    home.open()
    code, said = home.run_all()
    assert code == 1
    assert home.filed() == ["D-0003"]
    assert "refused this document while the mailbox still reads" in said
    # The mailbox was heard again to weigh the refusal, and nothing went
    # anywhere else.
    assert sum(1 for ops in home.box.posts() if "GetMailbox" in ops) == 2
    assert all(h == "de.scalable.capital" for m, h, p, o in home.box.requests)


def test_a_refused_file_with_the_mailbox_refused_too_stops_as_signed_out(home):
    home.box.docs = [doc("D-0004", "2031-03-04"), doc("D-0003", "2031-03-03")]
    home.box.files["D-0004"] = (401, "text/html", "no", None)
    home.open()

    original = home.box.answer

    def refuse_after_first(route):
        if route.request.method == "POST" and sum(
                1 for ops in home.box.posts() if "GetMailbox" in ops) >= 1:
            home.box.refuse_list = 401
        return original(route)

    home.context.unroute("**/*")
    home.context.route("**/*", refuse_after_first)
    stop, said = home.stops("--all", "--yes")
    assert stop.code == 0
    assert home.box.asked_files() == ["D-0004"]
    assert "Your session has expired" in said
    assert home.filed() == []


def test_three_refused_files_in_a_row_stop_the_run_and_ask_for_a_recording(home):
    """Each refused file reloads the person's mailbox tab to weigh the
    refusal. Three in a row while the mailbox still reads means the file
    request is likely not the one this app guessed, so the run stops
    rather than reload the tab once for every document."""
    home.box.docs = [doc("D-0%03d" % n, "2031-03-%02d" % n) for n in range(5, 0, -1)]
    for n in range(5, 0, -1):
        home.box.files["D-0%03d" % n] = (403, "text/html", "no", None)
    home.open()
    stop, said = home.stops("--all", "--yes")
    assert stop.code == 0
    assert home.box.asked_files() == ["D-0005", "D-0004", "D-0003"]
    assert "Three documents in a row were refused" in said
    assert "recording of you opening one PDF" in said
    assert home.filed() == []
    assert len(home.failure_files()) >= 1
    # One reload to list, one for each refusal weighed, and no more.
    assert sum(1 for ops in home.box.posts() if "GetMailbox" in ops) == 4
    no_mutation(home)


def test_a_file_saved_between_refusals_starts_the_count_again(home):
    home.box.docs = [doc("D-0%03d" % n, "2031-03-%02d" % n) for n in range(5, 0, -1)]
    for n in (5, 4, 2, 1):
        home.box.files["D-0%03d" % n] = (403, "text/html", "no", None)
    home.open()
    code, said = home.run_all()
    assert code == 1
    assert sorted(home.box.asked_files()) == ["D-0001", "D-0002", "D-0003", "D-0004", "D-0005"]
    assert home.filed() == ["D-0003"]
    assert "in a row were refused" not in said


def test_a_file_over_the_size_limit_is_refused(home, monkeypatch):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    monkeypatch.setattr(intake, "DOCUMENT_BYTES", 3000)
    home.open()
    code, said = home.run_all()
    assert code == 1
    assert home.filed() == []
    assert "larger than PaperPull takes in" in said


def test_an_answer_that_is_no_pdf_is_not_saved(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.files["D-0003"] = (200, "text/html", "<html>Anmelden</html>" * 200, None)
    home.open()
    code, said = home.run_all()
    assert code == 1
    assert home.filed() == []
    assert "was not a PDF" in said


# -- the download path ------------------------------------------------------------

def test_the_download_path_hands_delivery_what_its_real_functions_take(home, monkeypatch):
    """The run's real path into delivery, held to delivery's own signatures
    by testkit.StrictDelivery. A document that prints its own day is placed
    strictly in its folder, and one that prints another day is placed for
    Manual Review, never strictly. Nothing is ever delivered from a page or
    drawn, since the file is taken from inside the page as bytes."""
    spy = testkit.StrictDelivery().install(monkeypatch)
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02")]
    home.box.files["D-0002"] = (200, "application/pdf", pdf_for("D-0002", "2031-02-09"), None)
    home.open()
    home.run_all()
    assert [c.name for c in spy.calls] == ["place", "place"]
    by_strict = {c.arguments["strict"]: c.arguments for c in spy.calls}
    filed, review = by_strict[True], by_strict[False]
    assert filed["data"] == pdf_for("D-0003", "2031-03-03")
    assert Path(filed["out_path"]).is_relative_to(home.out)
    assert "Manual Review" not in Path(filed["out_path"]).parts
    assert filed["journal"] is not None
    assert review["data"] == pdf_for("D-0002", "2031-02-09")
    assert "Manual Review" in Path(review["out_path"]).parts
    assert home.filed() == ["D-0003"]
    assert len(home.in_review()) == 1


# -- identity ---------------------------------------------------------------------

def test_a_pdf_that_prints_another_day_goes_to_manual_review(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.files["D-0003"] = (200, "application/pdf", pdf_for("D-0003", "2031-03-07"), None)
    home.open()
    code, said = home.run_all()
    assert code == 1
    assert home.filed() == []
    assert len(home.in_review()) == 1
    assert "does not print the day the mailbox lists it for" in said
    assert len(home.failure_files()) == 1


def test_a_document_that_could_not_be_kept_for_review_is_a_failed_one(home):
    """The start of a PDF was counted as in Manual Review, with nothing there (#333)."""
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.files["D-0003"] = (200, "application/pdf", pdf_for("D-0003", "2031-03-03")[:60], None)
    home.open()
    _code, said = home.run_all()
    assert home.filed() == [] and home.in_review() == []
    assert "cut short" in said and "Manual Review" not in said
    assert [r["state"] for r in home.store("progress.json").values()] == ["Failed"]


def test_with_refuse_wrong_documents_a_pdf_of_another_day_is_not_kept(home):
    home.config["refuse_wrong_documents"] = True
    home.write_config()
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.files["D-0003"] = (200, "application/pdf", pdf_for("D-0003", "2031-03-07"), None)
    home.open()
    home.run_all()
    assert home.filed() == [] and home.in_review() == []


def test_a_utc_time_late_in_the_evening_is_the_next_day_in_germany(home):
    home.box.docs = [doc("D-0003", "2031-03-03T23:30:00Z")]
    home.box.files["D-0003"] = (200, "application/pdf", pdf_for("D-0003", "2031-03-04"), None)
    home.open()
    home.run_all()
    assert home.filed() == ["D-0003"]
    assert any(p.name.startswith("2031-03-04 ") for p in home.out.rglob("*.pdf"))


# -- resume -------------------------------------------------------------------------

def test_resume_with_nothing_listed_stops_as_a_list_not_read(home):
    home.open()
    with pytest.raises(ListNotRead):
        docs.main(["--config", str(home.cfg), "--resume"])
    assert home.box.requests == []


def test_resume_after_a_stopped_listing_says_so_and_stops_unread(home):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02")]
    home.config["pilot_count"] = 1
    home.write_config()
    home.open()
    home.run("--pilot")
    home.box.box_extra = {"nextCursor": "c2"}
    home.stops("--discover")
    home.box.box_extra = {}
    home.capsys.readouterr()
    getattr(site, "forget", lambda: None)()
    with pytest.raises(ListNotRead):
        docs.main(["--config", str(home.cfg), "--resume"])
    said = " ".join(home.capsys.readouterr().out.split())
    assert "stopped before it read" in said
    assert home.filed() == ["D-0002", "D-0003"]


def test_a_list_that_stops_while_a_resume_takes_documents_leaves_it_unread(home):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02")]
    home.config["pilot_count"] = 1
    home.write_config()
    home.open()
    home.run("--pilot")
    home.box.box_extra = {"nextCursor": "c2"}
    home.capsys.readouterr()
    getattr(site, "forget", lambda: None)()
    with pytest.raises(ListNotRead):
        docs.main(["--config", str(home.cfg), "--resume"])
    assert not home.listed_whole()
    assert home.filed() == ["D-0003"]


# -- login and diagnose -----------------------------------------------------------

def test_login_says_signed_in_only_when_the_mailbox_answered(home):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("U-0009", "2031-03-09", read=False)]
    home.open()
    code, said = home.run("--login")
    assert "Success: the mailbox answered, with 2 document(s), 1 of them read." in said
    home.open(ORIGIN + "/standin/overview")
    code, said = home.run("--login")
    assert "Success" not in said and "not on your mailbox" in said
    assert home.box.requests == []
    assert home.page.url.endswith("/standin/overview")


def test_diagnose_counts_the_mailbox_and_keeps_no_value(home):
    home.box.docs = [doc("D-0003", "2031-03-03"),
                     doc("U-0009", "2031-03-09", read=False, name=SECRET_NAME)]
    home.open()
    code, said = home.run("--diagnose")
    report = json.loads((home.out / "Diagnostics" / "diagnose-documents.json").read_text(
        encoding="utf-8"))
    assert report["mailbox"]["documents"] == 2 and report["mailbox"]["unread"] == 1
    assert report["mailbox"]["paths_on_host"] == 1
    assert home.box.asked_files() == []
    no_mutation(home)
    # The survey keeps the page's own path, as every Diagnose does, and no
    # document's id, file name or path.
    home.nothing_private(said, ["U-0009", "D-0003", SECRET_NAME, ACCOUNT_ID, "/standin/download"])


def test_three_refused_files_in_a_row_leave_their_own_reason_in_a_failure_file(home):
    """The first refused file writes the run's failure file. The stop three
    refusals later still has to leave its own reason in one, since that is
    the file the README asks to have attached to #170."""
    home.box.docs = [doc("D-0%03d" % n, "2031-03-%02d" % n) for n in range(5, 0, -1)]
    for n in range(5, 0, -1):
        home.box.files["D-0%03d" % n] = (403, "text/html", "no", None)
    home.open()
    stop, said = home.stops("--all", "--yes")
    assert "Three documents in a row were refused" in said
    reasons = [json.loads(f.read_text(encoding="utf-8")).get("reason")
               for f in home.failure_files()]
    assert "three documents in a row were refused" in reasons, reasons


def test_a_document_of_another_account_whose_id_ends_alike_waits(home):
    """Two accounts of one sign-in whose ids end in the same four letters
    are still two accounts. A document listed under the first is left
    waiting while the mailbox shows the second, never asked for there."""
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02")]
    home.config["pilot_count"] = 1
    home.write_config()
    home.open()
    home.run("--pilot")
    assert home.filed() == ["D-0003"]
    home.box.account_id = "ACCT-3M8R-9X4Z"      # ends as ACCOUNT_ID does
    assert home.box.account_id[-4:] == ACCOUNT_ID[-4:]
    home.box.docs = [doc("B-0005", "2031-03-05")]
    home.open()
    code, said = home.run_all()
    assert home.box.asked_files() == ["B-0005"]
    assert home.filed() == ["B-0005", "D-0003"]
    assert "no longer lists this document" not in said
    no_mutation(home)


def test_a_record_kept_before_refs_is_given_one_and_taken(home):
    """A document recorded by 0.74.0 holds the account's label only. The
    next Discover that lists it gives it the ref, and it is taken."""
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02")]
    home.config["pilot_count"] = 1
    home.write_config()
    home.open()
    home.run("--pilot")
    kept = home.out / "discovery.json"
    records = json.loads(kept.read_text(encoding="utf-8"))
    for rec in records.values():
        rec.pop("account_ref", None)
    kept.write_text(json.dumps(records), encoding="utf-8")
    home.open()
    code, said = home.run_all()
    assert code == 0
    assert home.filed() == ["D-0002", "D-0003"]
    records = json.loads(kept.read_text(encoding="utf-8"))
    assert all(rec.get("account_ref") == site.account_ref(ACCOUNT_ID)
               for rec in records.values())


def test_a_document_not_taken_leaves_a_readable_reason_in_the_failure_file(home):
    """The reason has to pass the failure file's own check of a step's
    words, or it leaves as "unnamed step"."""
    home.box.docs = [doc("D-0004", "2031-03-04"), doc("D-0003", "2031-03-03")]
    home.box.files["D-0004"] = (403, "text/html", "no", None)
    home.open()
    code, said = home.run_all()
    assert code == 1
    reasons = [json.loads(f.read_text(encoding="utf-8")).get("reason")
               for f in home.failure_files()]
    assert reasons == ["the document file was not taken"], reasons


# -- the run reaches the mailbox itself (#170, MelleD's 0.74.0 test) ----------------
#
# Every recording's first step was a press on the site's own navigation link
# that landed on the mailbox in the same tab. Its address is read from that
# link and loaded, the page's own list heard during that one load. Nothing is
# pressed, nothing leaves the tab's own host, and a sign-in or check page is
# never moved.

def test_a_run_from_a_signed_in_page_reaches_the_mailbox_by_its_own_link(home):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02"),
                     doc("U-0009", "2031-03-09", read=False)]
    home.open(ORIGIN + OVERVIEW)
    code, said = home.run_all()
    assert code == 0, said
    assert home.filed() == ["D-0002", "D-0003"]
    assert home.page.url == ORIGIN + MAILBOX
    # Loaded once, the list heard in that load, not loaded and then reloaded.
    assert home.box.loads() == 1
    assert sorted(home.box.asked_files()) == ["D-0002", "D-0003"]
    assert home.listed_whole()
    no_mutation(home)


def test_the_same_link_in_two_menus_is_one_mailbox(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.nav = [("Mailbox", MAILBOX), ("Overview", OVERVIEW), ("Postfach", ORIGIN + MAILBOX)]
    home.open(ORIGIN + OVERVIEW)
    code, said = home.run_all()
    assert code == 0, said
    assert home.filed() == ["D-0003"]


def test_a_resume_whose_tab_was_moved_reaches_the_mailbox_again(home):
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02")]
    home.config["pilot_count"] = 1
    home.write_config()
    home.open()
    home.run("--pilot")
    assert home.filed() == ["D-0003"]
    home.open(ORIGIN + OVERVIEW)
    code, said = home.run("--resume")
    assert code == 0, said
    assert home.filed() == ["D-0002", "D-0003"]
    assert home.page.url == ORIGIN + MAILBOX
    no_mutation(home)


@pytest.mark.parametrize("href", [
    "https://evil.example/standin/mailbox",
    "http://de.scalable.capital/standin/mailbox",
    "https://secure.scalable.capital/standin/mailbox",
    "https://de.scalable.capital.evil.example/standin/mailbox",
    "/standin/mailbox-archive",
    "/standin/mailbox/old",
    "javascript:location='/standin/mailbox'",
])
def test_a_link_that_is_not_the_mailbox_on_its_own_host_is_never_followed(home, href):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.nav = [("Mailbox", href)]
    home.open(ORIGIN + OVERVIEW)
    stop, said = home.stops("--discover")
    assert "not on your mailbox" in said
    assert home.page.url == ORIGIN + OVERVIEW
    # The stand-in is routed for every request of every host and keeps each
    # one before it answers, so this holds for the hrefs off the host too.
    assert not any(h != "de.scalable.capital" for m, h, p, o in home.box.requests)
    assert home.box.requests == []
    assert not home.listed_whole()


def test_two_different_mailbox_links_are_not_chosen_between(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.nav = [("Mailbox", MAILBOX), ("Mailbox", "/elsewhere/mailbox")]
    home.open(ORIGIN + OVERVIEW)
    stop, said = home.stops("--discover")
    assert "not on your mailbox" in said
    assert home.page.url == ORIGIN + OVERVIEW
    assert home.box.requests == []


def test_a_mailbox_link_whose_words_the_guard_refuses_is_not_followed(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.nav = [("Postfach l\u00f6schen", MAILBOX)]
    home.open(ORIGIN + OVERVIEW)
    stop, said = home.stops("--discover")
    assert home.page.url == ORIGIN + OVERVIEW
    assert home.box.requests == []


def test_a_page_showing_a_code_prompt_is_never_moved(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.open(ORIGIN + CHECK)
    stop, said = home.stops("--discover")
    assert "Security challenge detected" in said
    assert home.page.url == ORIGIN + CHECK
    assert home.box.requests == []
    assert not home.listed_whole()


def test_a_mailbox_link_that_lands_on_a_sign_in_page_stops_as_signed_out(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.mailbox_page = "<title>Login</title><input type=password>"
    home.open(ORIGIN + OVERVIEW)
    stop, said = home.stops("--discover")
    assert "the session has ended" in said
    assert home.box.posts() == []
    assert not home.listed_whole()
    assert home.filed() == []


def test_diagnose_and_login_never_move_a_tab_off_the_mailbox(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.open(ORIGIN + OVERVIEW)
    home.run("--diagnose")
    home.run("--login")
    assert home.page.url == ORIGIN + OVERVIEW
    assert home.box.loads() == 0


# -- a document whose printed day matches is filed (#170, MelleD's 0.74.0 test) -----

def letter_pdf(ident: str, *lines) -> bytes:
    return testkit.text_pdf(["Scalable Capital Musterbank", "Dokument %s" % ident,
                             *lines, "Seite 1 von 1"])


@pytest.mark.parametrize("name, line", [
    # A letter's place and day, the space lost in the PDF's text.
    ("Jahressteuerbescheinigung_2030.pdf", "M\u00fcnchen,03.03.2031"),
    ("Mitteilung_Bedingungen.pdf", "Berlin,3. M\u00e4rz 2031"),
    # A German month written short, and an English one.
    ("Wichtige_Information.pdf", "Datum 3. M\u00e4r. 2031"),
    ("Tax_certificate_2030.pdf", "Date 3 March 2031"),
    ("General_notice.pdf", "March 3, 2031"),
])
def test_a_tax_certificate_or_notice_printing_its_own_day_is_filed(home, name, line):
    home.box.docs = [doc("D-0003", "2031-03-03", name=name)]
    home.box.files["D-0003"] = (200, "application/pdf", letter_pdf("D-0003", line), None)
    home.open()
    code, said = home.run_all()
    assert code == 0, said
    assert home.filed() == ["D-0003"]
    assert home.in_review() == []


def test_a_document_made_late_at_night_printing_the_utc_day_is_filed(home):
    # 23:30 UTC is the next day in Germany, which the mailbox and the file
    # name keep. The PDF prints the day the same moment is in UTC.
    home.box.docs = [doc("D-0003", "2031-03-03T23:30:00Z", name="Jahressteuerbescheinigung.pdf")]
    home.box.files["D-0003"] = (200, "application/pdf",
                                letter_pdf("D-0003", "Datum 03.03.2031"), None)
    home.open()
    code, said = home.run_all()
    assert code == 0, said
    assert home.filed() == ["D-0003"]
    assert any(p.name.startswith("2031-03-04 ") for p in home.out.rglob("*.pdf"))


@pytest.mark.parametrize("row, line", [
    ("2031-03-03", "M\u00fcnchen,02.03.2031"),          # a day alone, the day before
    ("2031-03-03", "M\u00fcnchen,04.03.2031"),          # and the day after
    ("2031-03-03T12:00:00Z", "Datum 04.03.2031"),       # midday, the next day
    ("2031-03-03T23:30:00Z", "Datum 05.03.2031"),       # two days on
    ("2031-03-03", "Betrag 1,03.03.2031"),              # the day inside a longer number
    ("2031-03-03", "Datum 3 Mar 2032"),                 # another year
])
def test_a_pdf_that_prints_another_day_still_goes_to_manual_review(home, row, line):
    home.box.docs = [doc("D-0003", row)]
    home.box.files["D-0003"] = (200, "application/pdf", letter_pdf("D-0003", line), None)
    home.open()
    code, said = home.run_all()
    assert code == 1
    assert home.filed() == []
    assert len(home.in_review()) == 1


def test_a_document_in_manual_review_says_which_day_it_printed_as_yes_or_no(home):
    home.box.docs = [doc("D-0003", "2031-03-03T10:00:00Z")]
    home.box.files["D-0003"] = (200, "application/pdf",
                                letter_pdf("D-0003", "Datum 02.03.2031"), None)
    home.open()
    home.run_all()
    files = home.failure_files()
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    found = json.loads(text)
    day = json.dumps(found)
    assert '"prints_day_before": true' in day and '"prints_day_after": false' in day
    assert '"row_has_time": true' in day and '"text_read": true' in day
    assert "2031" not in text and "D-0003" not in text


def test_the_site_itself_never_moves_a_tab_showing_a_check(home):
    """The run stops on a check before it reaches the site's code, and the
    site's own reach holds the same line when asked directly."""
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.open(ORIGIN + CHECK)
    site.forget()
    with pytest.raises(site.NotThere):
        site.hear(home.page, wait_ms=2000)
    assert home.page.url == ORIGIN + CHECK
    assert home.box.requests == []
    with pytest.raises(site.NotThere):
        site.hear(home.page, wait_ms=2000, reach=False)



# -- repairs after review (review-scalable-170.md) ---------------------------------

def test_a_tab_moved_off_the_mailbox_during_a_run_is_never_moved_back(home, monkeypatch):
    """Only the start of a run reaches the mailbox. A list heard again for a
    later document never moves a tab the person took elsewhere, and the run
    stops as it did before (review item 1)."""
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02")]
    monkeypatch.setattr(site, "FRESH_SECONDS", -1)
    moved = []

    def move(app, factor=1.0):
        if not moved:
            moved.append(home.box.loads())
            home.page.goto(ORIGIN + OVERVIEW)
    monkeypatch.setattr(docs.App, "_delay", move)
    home.open(ORIGIN + OVERVIEW)
    stop, said = home.stops("--all", "--yes")
    assert home.filed() == ["D-0003"]
    assert home.page.url == ORIGIN + OVERVIEW
    assert "not on your mailbox" in said
    assert "only when a run starts" in said
    # No mailbox load after the person moved the tab.
    assert home.box.loads() == moved[0]


def test_a_refused_file_weighed_never_moves_the_tab(home, monkeypatch):
    """A refused file has the list heard again, which never reaches."""
    calls = []
    real = site.hear

    def spy(page, wait_ms=None, reach=False):
        calls.append(reach)
        return real(page, wait_ms, reach)
    monkeypatch.setattr(site, "hear", spy)
    home.box.docs = [doc("D-0004", "2031-03-04"), doc("D-0003", "2031-03-03")]
    home.box.files["D-0004"] = (403, "text/html", "no", None)
    home.open(ORIGIN + OVERVIEW)
    home.run_all()
    assert calls[0] is True and not any(calls[1:]), calls
    assert home.filed() == ["D-0003"]


def test_a_mailbox_link_with_a_query_is_the_same_mailbox_loaded_plain(home):
    home.box.docs = [doc("D-0003", "2031-03-03")]
    home.box.nav = [("Mailbox", MAILBOX), ("Letter", MAILBOX + "?doc=D-0003#top")]
    home.open(ORIGIN + OVERVIEW)
    code, said = home.run_all()
    assert code == 0, said
    assert home.page.url == ORIGIN + MAILBOX
    assert home.filed() == ["D-0003"]


def test_a_resume_reaches_the_mailbox_once_at_its_start(home, monkeypatch):
    calls = []
    real = site.hear

    def spy(page, wait_ms=None, reach=False):
        calls.append(reach)
        return real(page, wait_ms, reach)
    home.box.docs = [doc("D-0003", "2031-03-03"), doc("D-0002", "2031-02-02"),
                     doc("D-0001", "2031-01-01")]
    home.config["pilot_count"] = 1
    home.write_config()
    home.open()
    home.run("--pilot")
    home.open(ORIGIN + OVERVIEW)
    monkeypatch.setattr(site, "hear", spy)
    code, said = home.run("--resume")
    assert code == 0, said
    assert calls and calls[0] is True and not any(calls[1:]), calls
    assert home.filed() == ["D-0001", "D-0002", "D-0003"]
