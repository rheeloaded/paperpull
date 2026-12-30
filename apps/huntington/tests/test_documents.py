"""The documents list and its PDFs, read from an invented site.

The site has the shape the real page's own requests have: one address for the
accounts, one for each account's records, and one for each PDF, all on the
online banking host and all in JSON but the last. A real browser asks for
them, so what the page's script may reach is held here too. Every account,
id, title and date is made up.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import huntington_docs as app_mod
import huntington_site as site
from paperpull_core import run_reporting

HUB = "https://onlinebanking.huntington.com/rol/Retail/AccountServices/Hub"
API = "/rol/Retail/api/documents/1.0/statements/accounts"
CHECKING, LOAN = "Everyday Checking (...1111)", "Home Loan (...2222)"


def record(rid, kind="statement", title="", start="", end=""):
    return {"recordId": rid, "recordType": kind, "title": title, "startDate": start, "endDate": end}


def month(n, rid=None):
    return record(rid or f"st%2F{n}%3D", title=f"{n:02}/02/2031 - {n + 1:02}/03/2031",
                  start=f"2031-{n:02}-02", end=f"2031-{n + 1:02}-03")


def pdf(text):
    return b"%PDF-1.4\n%" + text.encode() + b"\n" + b"0" * 3000 + b"\n%%EOF"


class Site:
    """The invented site, and everything that was asked of it."""

    def __init__(self):
        self.accounts = [
            {"accountId": "aaa1", "nickname": "Everyday  Checking", "productType": "DDA",
             "accountNumberLastFour": "1111"},
            {"accountId": "bbb2", "nickname": "", "productType": "Home Loan", "accountNumberLastFour": "2222"}]
        self.records = {
            "aaa1": [month(n) for n in (8, 7, 6)],
            "bbb2": [month(8, "loan8"),
                     record("esc1", title="02/11/2031 Escrow Analysis", start="2031-02-11", end="2031-02-11"),
                     record("tax1", "taxDocument", "2030 1098 YEAR-END STATEMENT", "2030-01-01", "2030-12-31"),
                     record("let1", "correspondence", "03/04/2031 Correspondence", "2031-03-04", "2031-03-07")]}
        self.asked = []
        self.answers = {}       # path, or the end of one, to {status, body, headers}
        self.signed_out = False

    def handle(self, route):
        request = route.request
        parts = urlsplit(request.url)
        path = parts.path
        self.asked.append((request.method, parts.hostname, path))
        for end, answer in self.answers.items():
            if path.endswith(end):
                return route.fulfill(**answer)
        if self.signed_out and path.startswith("/rol/"):
            return route.fulfill(status=302, headers={"location": "https://www.huntington.com/login"})
        if path == API:
            return self.json(route, {"statementAccounts": self.accounts})
        for account, records in self.records.items():
            if path == f"{API}/{account}/records":
                return self.json(route, {"records": records})
            for rec in records:
                if path == f"{API}/{account}/records/{rec['recordId']}/view":
                    assert parts.query == f"type={rec['recordType']}"
                    return route.fulfill(status=200, content_type="application/pdf",
                                         body=pdf(f"{account} {rec['recordId']}"))
        body = "<olb-feat-viewstatements></olb-feat-viewstatements>" if path.endswith("ViewStatements") else "Hello"
        return route.fulfill(status=200, content_type="text/html",
                             body="<!doctype html><title>Banking</title>%s"
                                  "<button onclick=\"window.pressed='pay'\">Pay now</button>" % body)

    @staticmethod
    def json(route, body):
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    def pdfs(self):
        return [path for _method, _host, path in self.asked if path.endswith("/view")]

    def lists(self):
        return [path for _method, _host, path in self.asked if path == API]


@pytest.fixture(scope="module")
def browser():
    api = pytest.importorskip("playwright.sync_api")
    with api.sync_playwright() as driver:
        try:
            launched = driver.chromium.launch()
        except api.Error as e:
            pytest.skip("no browser to drive: %s" % e)
        try:
            yield launched
        finally:
            launched.close()


@pytest.fixture
def bank():
    return Site()


@pytest.fixture
def page(browser, bank, monkeypatch):
    monkeypatch.setattr(site, "PAGE_WAIT_MS", 1500)
    site.forget_list()
    context = browser.new_context()
    context.route("**/*", bank.handle)
    tab = context.new_page()
    tab.goto(site.URLS["documents"])
    bank.asked.clear()
    yield tab
    site.forget_list()
    context.close()


# -- the list ------------------------------------------------------------------

def test_every_record_of_every_account_is_listed_and_nothing_is_pressed(page, bank):
    docs = site.collect_documents(page)
    assert [(d["account"], d["category"], d["date"]) for d in docs] == [
        (CHECKING, "Statement", "2031-09-03"), (CHECKING, "Statement", "2031-08-03"),
        (CHECKING, "Statement", "2031-07-03"), (LOAN, "Statement", "2031-09-03"),
        (LOAN, "Escrow Analysis", "2031-02-11"), (LOAN, "Tax Document", "2030-12-31"),
        (LOAN, "Correspondence", "2031-03-04")]
    assert {(method, host) for method, host, _ in bank.asked} == {("GET", "onlinebanking.huntington.com")}
    assert page.evaluate("window.pressed") is None


def test_an_account_with_no_documents_leaves_the_others(page, bank):
    bank.records["aaa1"] = []
    assert {d["account"] for d in site.collect_documents(page)} == {LOAN}


BAD = {
    "an error": {"status": 500, "content_type": "application/json", "body": '{"message": "PRIVATE"}'},
    "a limit": {"status": 429, "content_type": "application/json", "body": "{}"},
    "no JSON": {"status": 200, "content_type": "application/json", "body": "PRIVATE"},
    "another shape": {"status": 200, "content_type": "application/json", "body": '{"rows": ["PRIVATE"]}'},
    "rows of text": {"status": 200, "content_type": "application/json",
                     "body": '{"records": ["PRIVATE"], "statementAccounts": ["PRIVATE"]}'},
}
OUT = {
    "refused": {"status": 401, "content_type": "application/json", "body": "{}"},
    "forbidden": {"status": 403, "content_type": "application/json", "body": "{}"},
    "a page": {"status": 200, "content_type": "text/html", "body": "<p>PRIVATE</p>"},
    "a redirect": {"status": 302, "headers": {"location": "https://elsewhere.example/PRIVATE"}},
}
# A limit may be answered as a page, as a sign-in is.
LIMITS = {"in JSON": BAD["a limit"],
          "as a page": {"status": 429, "content_type": "text/html", "body": "<p>PRIVATE</p>"}}


@pytest.mark.parametrize("answer", BAD.values(), ids=BAD)
@pytest.mark.parametrize("which", ["/accounts", "/bbb2/records"])
def test_a_list_that_did_not_come_whole_is_no_list(page, bank, which, answer):
    """The second account's too, so a run never passes for having read it."""
    bank.answers[which] = answer
    with pytest.raises(site.ListStopped) as stop:
        site.collect_documents(page)
    assert site.last_stop() and "PRIVATE" not in site.last_stop() + str(stop.value)
    assert not site.list_ready(page) or which != "/accounts"


@pytest.mark.parametrize("answer", OUT.values(), ids=OUT)
@pytest.mark.parametrize("which", ["/accounts", "/bbb2/records"])
def test_a_sign_in_in_place_of_a_list_is_a_sign_out(page, bank, which, answer):
    bank.answers[which] = answer
    with pytest.raises(site.SessionExpired):
        site.collect_documents(page)
    assert "elsewhere.example" not in {host for _method, host, _path in bank.asked}


@pytest.mark.parametrize("answer", LIMITS.values(), ids=LIMITS)
@pytest.mark.parametrize("which", ["/accounts", "/bbb2/records"])
def test_a_limit_on_the_list_is_no_sign_out(page, bank, which, answer):
    bank.answers[which] = answer
    with pytest.raises(site.ListStopped):
        site.collect_documents(page)
    assert site.last_stop() == site.BUSY


@pytest.mark.parametrize("change", [
    lambda b: b.accounts.clear(),
    lambda b: b.accounts[0].update(accountId="../payments"),
    lambda b: b.accounts[0].update(accountId=""),
    lambda b: b.accounts[1].update(nickname="everyday checking", accountNumberLastFour="1111"),
    lambda b: b.records["aaa1"][0].update(recordId="x/../../y"),
    lambda b: b.records["aaa1"][0].update(recordId=None),
    lambda b: b.records["aaa1"][0].update(recordType=""),
    lambda b: b.records["aaa1"].append(month(8)),
], ids=["no account", "an id that is a path", "no account id", "two accounts of one name",
        "a record id that is a path", "no record id", "no kind", "one record twice"])
def test_a_list_that_cannot_be_trusted_stops(page, bank, change):
    change(bank)
    with pytest.raises(site.ListStopped):
        site.collect_documents(page)


@pytest.mark.parametrize("url,stop", [
    (HUB, site.ListStopped), ("https://www.huntington.com/", site.ListStopped),
    ("https://onlinebanking.huntington.com/rol/Retail/auth/x", site.SessionExpired)])
def test_the_list_is_asked_for_only_on_the_documents_page(page, bank, url, stop):
    page.goto(url)
    bank.asked.clear()
    with pytest.raises(stop):
        site.collect_documents(page)
    assert bank.asked == []


@pytest.mark.parametrize("script", ["_JSON_JS", "_PDF_JS"])
@pytest.mark.parametrize("path", ["https://elsewhere.example/a", "//elsewhere.example/a",
                                  "http://onlinebanking.huntington.com/a",
                                  "https://www.huntington.com/a",
                                  "https://onlinebanking.huntington.com:8443/a"])
def test_the_pages_script_asks_no_other_address(page, bank, script, path):
    from playwright.sync_api import Error
    with pytest.raises(Error, match="Refusing"):
        site.intake.evaluate(page, getattr(site, script), path)
    assert bank.asked == []


# -- one PDF ---------------------------------------------------------------------

def test_a_pdf_is_fetched_at_the_address_the_pages_button_uses(page, bank, tmp_path):
    docs = site.collect_documents(page)
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is True
    # The id is used as it came, percent-encoded already.
    assert bank.pdfs() == [f"{API}/aaa1/records/st%2F8%3D/view"]
    assert (tmp_path / "a.pdf").read_bytes() == pdf("aaa1 st%2F8%3D")
    assert page.evaluate("window.pressed") is None


@pytest.mark.parametrize("answer", OUT.values(), ids=OUT)
def test_a_refusal_is_that_documents_own_when_the_list_still_reads(page, bank, tmp_path, answer):
    docs = site.collect_documents(page)
    bank.answers["st%2F8%3D/view"] = answer
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is False
    assert site.last_refusal() == "refused"
    assert len(bank.lists()) == 2
    assert site.download_document(page, docs[1], tmp_path / "b.pdf") is True
    assert not (tmp_path / "a.pdf").exists()


@pytest.mark.parametrize("lists,stop", [(OUT["refused"], site.SessionExpired), (BAD["an error"], site.ListStopped)])
def test_a_refusal_with_no_list_behind_it_stops_the_run(page, bank, tmp_path, lists, stop):
    docs = site.collect_documents(page)
    bank.answers.update({"/view": OUT["refused"], "/accounts": lists})
    with pytest.raises(stop):
        site.download_document(page, docs[0], tmp_path / "a.pdf")


@pytest.mark.parametrize("answer,why", [
    ({"status": 200, "content_type": "application/json", "body": '{"error": 1}'}, "unreadable"),
    ({"status": 200, "content_type": "application/pdf", "body": ""}, "unreadable"),
    ({"status": 400, "content_type": "application/json", "body": "{}"}, "error"),
    ({"status": 404, "content_type": "application/json", "body": "{}"}, "error"),
    (BAD["an error"], "error")])
def test_a_file_that_is_no_pdf_is_never_saved(page, bank, tmp_path, answer, why):
    docs = site.collect_documents(page)
    bank.answers["/view"] = answer
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is False
    assert site.last_refusal() == why and list(tmp_path.iterdir()) == []


def test_a_pdf_that_never_came_is_no_refusal(page, bank, tmp_path):
    docs = site.collect_documents(page)
    page.context.route("**/view*", lambda route: route.abort())
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is False
    assert site.last_refusal() == "unanswered" and len(bank.lists()) == 1


def test_a_pdf_too_large_and_a_kind_that_cannot_be_asked_for_say_so(page, bank, tmp_path, monkeypatch):
    bank.records["aaa1"].append(record("odd1", "a/b", "A thing", "2031-01-01", "2031-01-01"))
    docs = site.collect_documents(page)
    odd = next(d for d in docs if d["record_id"] == "odd1")
    assert site.download_document(page, odd, tmp_path / "a.pdf") is False
    assert site.last_refusal() == "unasked" and not bank.pdfs()

    def large(text):
        raise site.intake.TooLarge("too large")
    monkeypatch.setattr(site.intake, "decode", large)
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is False
    assert site.last_refusal() == "too_large" and list(tmp_path.iterdir()) == []


def test_every_way_a_pdf_is_not_had_has_words_of_its_own():
    assert set(app_mod.App._REFUSED) == {*site.REFUSALS, ""}
    notes = [note for note, _step, _reason in app_mod.App._REFUSED.values()]
    assert len(set(notes)) == len(notes)


def test_every_reason_reaches_the_failure_file_in_words(tmp_path):
    """The file masks each word it does not know, so a reason with one of
    those says nothing to whoever reads it."""
    said = {(step, reason) for _note, step, reason in app_mod.App._REFUSED.values()} | {
        ("fetch the document pdf", "too many requests"),
        ("read the documents list", "the documents list could not be read whole"),
        ("read the documents list again", "the documents list could not be read whole")}
    for n, (step, reason) in enumerate(sorted(said)):
        folder = tmp_path / str(n)
        app_mod.failure.write_failure(folder, command="all", step=step, reason=reason, page=None)
        (path,) = folder.rglob("failure-*.json")
        got = json.loads(path.read_text(encoding="utf-8"))
        assert (got["step"], got["reason"]) == (step, reason)


@pytest.mark.parametrize("answer", LIMITS.values(), ids=LIMITS)
def test_a_limit_on_downloads_stops_the_run(page, bank, tmp_path, answer):
    docs = site.collect_documents(page)
    bank.answers["/view"] = answer
    with pytest.raises(site.Limited):
        site.download_document(page, docs[0], tmp_path / "a.pdf")
    assert len(bank.lists()) == 1


def test_one_file_given_for_two_statements_is_refused(page, bank, tmp_path):
    docs = site.collect_documents(page)
    bank.answers["/view"] = {"status": 200, "content_type": "application/pdf", "body": pdf("same")}
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is True
    # Asked for again it is still itself.
    assert site.download_document(page, docs[0], tmp_path / "again.pdf") is True
    assert site.download_document(page, docs[1], tmp_path / "b.pdf") is False
    assert site.last_refusal() == "wrong" and not (tmp_path / "b.pdf").exists()


def test_a_document_listed_under_a_new_id_is_found_by_what_it_is(page, bank, tmp_path):
    old = dict(site.collect_documents(page)[0], record_id="from-another-session")
    assert site.download_document(page, old, tmp_path / "a.pdf") is True
    bank.records["aaa1"].append(month(8, "second"))
    site.forget_list()
    assert site.download_document(page, old, tmp_path / "b.pdf") is False
    assert site.last_refusal() == "alike"
    assert site.download_document(page, dict(old, title="gone"), tmp_path / "c.pdf") is False
    assert site.last_refusal() == "gone"


# -- a run ------------------------------------------------------------------------

@pytest.fixture
def run(page, tmp_path, monkeypatch):
    """Runs the app as its command line does, in the invented site's tab."""
    out = tmp_path / "out"
    cfg = tmp_path / "config.json"
    settings = {"owner": "Dana Example", "output_dir": str(out), "profile_dir": str(tmp_path / "profile"),
                "cdp_url": "http://127.0.0.1:9", "default_start_date": "", "min_pdf_bytes": 2000,
                "max_path_length": 240, "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5}
    monkeypatch.setattr(app_mod.browser_launcher, "ask_or_none", lambda prompt: None)
    monkeypatch.setattr(app_mod.App, "page", lambda self: setattr(self, "_work_page", page) or page)
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda path, least: SimpleNamespace(ok=True, reason="", size_bytes=3000, page_count=1))

    def go(*argv, **more):
        cfg.write_text(json.dumps({**settings, **more}), encoding="utf-8")
        site.forget_list()
        try:
            return app_mod.main([*argv, "--config", str(cfg)])
        except SystemExit as stop:
            return stop

    go.out = out
    go.saved = lambda: sorted(p.relative_to(out).as_posix() for p in out.rglob("*.pdf"))
    go.read = lambda name: json.loads((out / name).read_text(encoding="utf-8"))
    return go


EVERYTHING = [
    f"Correspondence/2031-03-04 Huntington Bank Correspondence - {LOAN}.pdf",
    f"Escrow Analyses/2031-02-11 Huntington Bank Escrow Analysis - {LOAN}.pdf",
    f"Statements/2031-07-03 Huntington Bank Statement - {CHECKING}.pdf",
    f"Statements/2031-08-03 Huntington Bank Statement - {CHECKING}.pdf",
    f"Statements/2031-09-03 Huntington Bank Statement - {CHECKING}.pdf",
    f"Statements/2031-09-03 Huntington Bank Statement - {LOAN}.pdf",
    f"Tax Documents/2030-12-31 Huntington Bank 1098 Tax Form - {LOAN}.pdf",
]


def test_a_run_saves_everything_once_and_a_repeat_skips_it(run, bank, capsys):
    assert run("--all", "--yes") == 0
    assert run.saved() == EVERYTHING
    asked = len(bank.pdfs())
    assert run("--all", "--yes") == 0
    assert run.saved() == EVERYTHING and len(bank.pdfs()) == asked
    index = (run.out / "Huntington Bank Document Index.csv").read_text(encoding="utf-8-sig")
    assert index.count(LOAN) and "aaa1" not in index
    # The site's own account id is kept nowhere.
    assert "bbb2" not in json.dumps([run.read("progress.json"), run.read("discovery.json")])


def test_a_pilot_takes_the_newest_and_honors_its_cap(run):
    assert run("--pilot", "--max-docs", "2") == 0
    assert run.saved() == EVERYTHING[4:6]


def test_a_run_starts_from_any_page_of_the_bank(run, page):
    page.goto(HUB)
    assert run("--pilot", "--max-docs", "1") == 0
    assert site.is_documents_url(page.url) and len(run.saved()) == 1


def test_a_kind_not_chosen_and_one_not_seen_before_are_left_out(run, bank, capsys):
    bank.records["aaa1"].append(record("new1", "somethingNew", "A thing", "2031-01-01", "2031-01-01"))
    assert run("--all", "--yes", document_types=["Tax Document"]) == 0
    assert run.saved() == EVERYTHING[-1:]
    assert "Left out, of a kind not chosen: 7" in capsys.readouterr().out


def test_the_first_shells_setting_is_read_as_no_choice(run):
    assert run("--discover", document_types=["Other Document"]) == 0
    assert len(run.read("discovery.json")) == 7


def test_two_records_alike_are_both_saved_and_keep_their_numbers(run, bank):
    twin = dict(bank.records["bbb2"][1], recordId="esc2")
    bank.records["bbb2"].append(twin)
    assert run("--all", "--yes") == 0
    both = [name for name in run.saved() if name.startswith("Escrow")]
    assert len(both) == 2 and any("(2)" in name for name in both)
    asked = len(bank.pdfs())
    # The site gives its rows in another order, and nothing is taken again.
    bank.records["bbb2"].reverse()
    assert run("--all", "--yes") == 0
    assert len(bank.pdfs()) == asked


@pytest.mark.parametrize("answers", [{"/bbb2/records": BAD["an error"]}, {"/accounts": OUT["refused"]}],
                         ids=["the second account", "signed out"])
@pytest.mark.parametrize("command", ["--discover", "--pilot", "--all"])
def test_a_list_that_stops_records_nothing_and_is_never_noted_whole(run, bank, command, answers):
    bank.answers.update(answers)
    assert isinstance(run(command, "--yes"), SystemExit)
    assert run.read("last-listing.json")["complete"] is False
    assert not run.saved() and not bank.pdfs()
    assert not (run.out / "discovery.json").exists() or run.read("discovery.json") == {}


def test_continue_after_a_list_that_stopped_reads_it_and_takes_what_is_new(run, bank):
    """A run with no sign-in window left the old list behind, all of it saved.
    Continue found nothing left and ended as a clean run, and the new
    statement was never seen."""
    newest = bank.records["aaa1"].pop(0)
    assert run("--all", "--yes") == 0
    before = run.saved()
    bank.records["aaa1"].insert(0, newest)
    bank.answers["/accounts"] = BAD["an error"]
    assert isinstance(run("--pilot"), SystemExit)
    bank.answers.clear()
    assert run("--resume") == 0
    assert sorted(set(run.saved()) - set(before)) == [EVERYTHING[4]]
    assert run.read("last-listing.json")["complete"] is True


def test_continue_stops_again_while_the_list_still_does_not_read(run, bank, capsys):
    assert run("--all", "--yes") == 0
    bank.answers["/accounts"] = BAD["an error"]
    assert isinstance(run("--discover"), SystemExit)
    capsys.readouterr()
    assert isinstance(run("--resume"), SystemExit)
    said = capsys.readouterr().out
    assert "reads it before anything else" in " ".join(said.split()) and "Nothing to" not in said
    assert run.read("last-listing.json")["complete"] is False


def test_continue_after_a_first_list_that_stopped_reads_it(run, bank):
    bank.answers["/accounts"] = BAD["an error"]
    assert isinstance(run("--discover"), SystemExit)
    bank.answers.clear()
    assert run("--resume") == 0
    assert run.saved() == EVERYTHING


@pytest.mark.parametrize("stopped_first", [False, True], ids=["a new install", "a dry run"])
def test_continue_with_nothing_listed_asks_for_a_run_that_lists(run, bank, capsys, stopped_first):
    if stopped_first:
        bank.answers["/accounts"] = BAD["an error"]
        assert isinstance(run("--discover"), SystemExit)
        bank.answers.clear()
    bank.asked.clear()
    assert isinstance(run("--resume", *(["--dry-run"] if stopped_first else [])), SystemExit)
    assert "have been listed yet" in " ".join(capsys.readouterr().out.split())
    assert bank.asked == []


def test_continue_after_a_whole_list_takes_only_what_is_left(run, bank):
    assert run("--discover") == 0
    assert run("--resume", "--max-docs", "3") == 0
    assert len(run.saved()) == 3
    assert run("--resume") == 0
    assert run.saved() == EVERYTHING and len(bank.pdfs()) == 7


def test_a_document_that_fails_is_left_for_the_next_run(run, bank):
    bank.answers["esc1/view"] = BAD["an error"]
    assert run("--all", "--yes") == 1
    assert run.saved() == [name for name in EVERYTHING if not name.startswith("Escrow")]
    bank.answers.clear()
    assert run("--resume") == 0
    assert run.saved() == EVERYTHING


def test_a_sign_out_partway_stops_the_run_and_keeps_what_was_saved(run, bank, monkeypatch, capsys):
    real = site.download_document

    def once(page, doc, path, **more):
        done = real(page, doc, path, **more)
        bank.answers.update({"/view": OUT["refused"], "/accounts": OUT["refused"]})
        return done
    monkeypatch.setattr(site, "download_document", once)
    assert isinstance(run("--all", "--yes"), SystemExit)
    assert len(run.saved()) == 1
    assert "session has expired" in capsys.readouterr().out
    states = [r["state"] for r in run.read("progress.json").values()]
    assert states == ["Completed"]


def test_a_list_that_stops_partway_is_not_that_documents_failure(run, bank, monkeypatch):
    real = site.download_document

    def once(page, doc, path, **more):
        done = real(page, doc, path, **more)
        bank.answers.update({"/view": OUT["refused"], "/accounts": BAD["an error"]})
        return done
    monkeypatch.setattr(site, "download_document", once)
    assert isinstance(run("--all", "--yes"), run_reporting.ListNotRead)
    assert [r["state"] for r in run.read("progress.json").values()] == ["Completed"]
    assert run.read("last-listing.json")["complete"] is False


def test_a_signed_out_browser_stops_before_anything_is_listed(run, page, bank):
    bank.signed_out = True
    page.goto("https://www.huntington.com/")
    assert isinstance(run("--discover"), SystemExit)
    assert run.read("last-listing.json")["complete"] is False
    assert not bank.lists()


def test_a_tab_showing_a_sign_in_is_not_moved_off_it(run, page, bank):
    page.goto("https://www.huntington.com/login")
    assert isinstance(run("--discover"), SystemExit)
    assert page.url == "https://www.huntington.com/login"


def test_the_whole_run_needs_a_yes(run, bank, monkeypatch):
    monkeypatch.setattr(app_mod, "ask", lambda prompt: "no")
    assert run("--all") == 0
    assert bank.asked == [] and not run.saved()


@pytest.mark.parametrize("answer", LIMITS.values(), ids=LIMITS)
def test_a_limit_partway_stops_the_run_and_continue_carries_on(run, bank, capsys, answer):
    assert run("--pilot", "--max-docs", "2") == 0
    bank.answers["/view"] = answer
    assert isinstance(run("--all", "--yes"), SystemExit)
    said = capsys.readouterr().out
    assert site.BUSY in said and "sign-in" not in said.split("Downloading")[-1]
    # The list was read whole, and nothing is held against the document.
    assert run.read("last-listing.json")["complete"] is True
    assert {r["state"] for r in run.read("progress.json").values()} == {"Completed"}
    failures = [json.loads(p.read_text(encoding="utf-8")) for p in run.out.rglob("failure-*.json")]
    assert [f["reason"] for f in failures] == ["too many requests"]
    bank.answers.clear()
    assert run("--resume") == 0
    assert run.saved() == EVERYTHING


LONG = "03/04/2031 Notice about a change to the terms and conditions of your account"


def test_two_letters_whose_long_titles_begin_alike_are_both_saved(run, bank):
    bank.records["aaa1"] = [record("one", "correspondence", LONG + " ending in May", "2031-03-04", "2031-03-07"),
                            record("two", "correspondence", LONG + " ending in June", "2031-03-04", "2031-03-07")]
    assert run("--all", "--yes") == 0
    letters = [name for name in run.saved() if name.startswith("Correspondence") and CHECKING in name]
    assert len(letters) == 2
    asked = len(bank.pdfs())
    bank.records["aaa1"].reverse()
    assert run("--all", "--yes") == 0
    assert len(bank.pdfs()) == asked


def test_a_short_title_keeps_the_key_it_had():
    """Else every document saved before would be taken again."""
    def key(title):
        return app_mod.Document(account=CHECKING, record_type="correspondence", title=title,
                                start="2031-03-04", end="2031-03-07").key
    sixty = "x" * 60
    assert key(sixty).endswith(":2031-03-04:2031-03-07:" + sixty)
    assert key(sixty + "a") != key(sixty + "b") != key(sixty)


@pytest.mark.parametrize("title", ["03/04/2031 Change in Terms and Conditions", "03/04/2031 Your offer",
                                   "03/04/2031 Privacy Notice", "03/04/2031 Marketing choices"])
def test_a_letter_is_saved_whatever_its_title(run, bank, title):
    bank.records["bbb2"][-1]["title"] = title
    assert run("--all", "--yes") == 0
    assert run.saved() == EVERYTHING


def test_a_letter_left_out_by_a_pattern_of_the_persons_own_is_counted_as_that(run, monkeypatch, capsys):
    rules = dict(app_mod.doc_types.load_rules(), skip_patterns=["correspondence"])
    monkeypatch.setattr(app_mod.doc_types, "load_rules", lambda *a: rules)
    assert run("--discover") == 0
    said = capsys.readouterr().out
    assert "by a skip pattern in document_rules.json: 1" in said and "kind not chosen" not in said


@pytest.mark.parametrize("kept", [True, False], ids=["a digest kept", "a record from before digests"])
def test_one_file_given_for_two_statements_is_refused_in_a_later_run_too(run, bank, kept):
    """The first run saved one statement's file. The next is given that same
    file for another statement."""
    assert run("--pilot", "--max-docs", "1") == 0
    progress = run.read("progress.json")
    (first,) = progress.values()
    assert len(first["pdf_sha256"]) == 64
    if not kept:
        del first["pdf_sha256"]
        (run.out / "progress.json").write_text(json.dumps(progress), encoding="utf-8")
    bank.answers["st%2F7%3D/view"] = {"status": 200, "content_type": "application/pdf",
                                      "body": Path(first["pdf_path"]).read_bytes()}
    assert run("--all", "--yes") == 1
    assert EVERYTHING[3] not in run.saved()
    assert [r["notes"] for r in run.read("progress.json").values() if r["state"] == "Failed"] == [
        "The PDF was another document's"]
    bank.answers.clear()
    assert run("--resume") == 0
    assert run.saved() == EVERYTHING


def test_a_history_moved_with_minimal_still_tells_another_statements_file(run, bank):
    """On the new computer none of the files are there, only the digests."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools"))
    migrate = pytest.importorskip("migrate")
    assert run("--pilot", "--max-docs", "1") == 0
    progress = run.read("progress.json")
    ((key, first),) = progress.items()
    file = Path(first["pdf_path"])
    bank.answers["st%2F7%3D/view"] = {"status": 200, "content_type": "application/pdf", "body": file.read_bytes()}
    file.unlink()
    moved = migrate._skip_fields(first, "Huntington Bank")
    assert "pdf_sha256" in moved and not {"title", "account", "record_id"} & set(moved)
    (run.out / "progress.json").write_text(json.dumps({key: dict(moved, pdf_path="")}), encoding="utf-8")
    (run.out / "discovery.json").unlink()
    assert run("--all", "--yes") == 1
    assert run.saved() == [n for n in EVERYTHING if n not in (EVERYTHING[3], EVERYTHING[4])]


def test_a_renamed_accounts_key_is_told_by_its_last_four():
    def key(account, start="2031-08-02"):
        return app_mod.Document(account=account, record_type="statement", title="T", start=start, end="e").key
    old = key(CHECKING)
    assert app_mod._renamed(old, key("Daily Checking (...1111)"))
    assert app_mod._renamed(old, key("A nickname much too long to fit in a key of forty (...1111)"))
    assert not app_mod._renamed(old, key("Everyday Checking (...2222)"))
    assert not app_mod._renamed(old, key("Daily Checking (...1111)", "2031-07-02"))
    assert not app_mod._renamed(old, old)
    assert not app_mod._renamed(key("My Checking"), key("Our Checking"))


def test_download_again_takes_a_documents_own_file(run):
    assert run("--pilot", "--max-docs", "2") == 0
    assert run("--pilot", "--max-docs", "2", "--redownload") == 0
    assert len(run.saved()) == 4


def test_a_letter_sent_twice_as_it_was_is_saved_in_a_later_run(run, bank):
    same = {"status": 200, "content_type": "application/pdf", "body": pdf("same")}
    bank.answers["/view"] = same
    bank.records["aaa1"] = []
    assert run("--all", "--yes", document_types=["Correspondence"]) == 0
    bank.records["aaa1"] = [record("let2", "correspondence", "05/04/2031 Correspondence", "2031-05-04", "2031-05-07")]
    assert run("--all", "--yes", document_types=["Correspondence"]) == 0
    assert len(run.saved()) == 2


def test_an_account_renamed_gives_its_own_files_and_another_account_does_not(run, bank):
    """A new nickname makes new names, as it always did, and is not taken for
    another document's file. Another account's statement of that period is."""
    bank.records = {"aaa1": [month(8)], "bbb2": []}
    assert run("--all", "--yes") == 0
    bank.accounts[0]["nickname"] = "Daily Checking"
    assert run("--all", "--yes") == 0
    assert len(run.saved()) == 2
    bank.records["bbb2"] = [month(8, "loan8")]
    bank.answers["loan8/view"] = {"status": 200, "content_type": "application/pdf", "body": pdf("aaa1 st%2F8%3D")}
    assert run("--all", "--yes") == 1
    assert len(run.saved()) == 2
