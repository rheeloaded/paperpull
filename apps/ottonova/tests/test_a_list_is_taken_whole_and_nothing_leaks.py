"""A list is taken only when it is whole and the tab stayed on the site, the
reports keep no word of the account, and Rename follows what a download wrote.
Every id, name and amount here is invented."""
import csv
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import storage  # noqa: F401  binds this provider's AppSpec
import ottonova_docs as app_mod
import ottonova_site as site
from test_reading_the_site import (APP, BASE, CLAIMS, DOCUMENTS, PROFILE, Page, Request,
                                   Response, doc, ident, lists)

OTHER = "00000000-0000-0000-0000-0000000000bb"


def listed(profile, name, payload, **kw):
    path = {"documents": "customer/customer", "claims": "claim/customer"}[name]
    return Response(f"{BASE}/api/{path}/profiles/{profile}/{name}", payload, **kw)


# -- a tab that left the site ----------------------------------------------

def test_a_tab_sent_off_the_site_keeps_nothing_it_was_answered():
    page = Page(lists(), lands="https://elsewhere.example/sign-in")
    with pytest.raises(site.SessionExpired):
        site.read_listing(page, timeout_ms=500)
    assert page.read == [] and not any(page.watchers.values())


def test_a_redirect_hop_to_another_site_keeps_nothing_even_if_it_came_back():
    page = Page(lists(), hops=["https://elsewhere.example/hop"])
    with pytest.raises(site.SessionExpired):
        site.read_listing(page, timeout_ms=500)
    assert page.read == []


def test_a_hop_to_another_site_is_not_taken_for_a_document(tmp_path):
    url = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(1)}/aggregate-pdf"
    page = Page([Response(url, body=b"%PDF-mine")], hops=["https://elsewhere.example/x"])
    with pytest.raises(site.SessionExpired):
        site.download_document(page, PROFILE, ident(1), tmp_path / "a.pdf")
    assert not list(tmp_path.iterdir()) and page.read == []


def test_a_document_page_that_ends_off_the_site_saves_nothing(tmp_path):
    url = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(1)}/aggregate-pdf"
    page = Page([Response(url, body=b"%PDF-mine")], lands="https://elsewhere.example/")
    with pytest.raises(site.SessionExpired):
        site.download_document(page, PROFILE, ident(1), tmp_path / "a.pdf")
    assert not list(tmp_path.iterdir())


def test_an_off_site_page_is_not_read_for_a_challenge_or_a_password():
    page = Page([], lands="https://elsewhere.example/")
    page.url = "https://elsewhere.example/"
    assert site.looks_signed_out(page) and site.detect_security_challenge(page) is None
    assert page.read == []


@pytest.mark.parametrize("headers", [
    {"link": '<https://www.ottonova.de/api/x?page=2>; rel="next"'},
    {"Link": '<https://www.ottonova.de/api/x?page=2>; rel=next, <y>; rel="last"'},
    {"x-total-count": "9"},
    {"x-total-count": "many"},
    {"x-next-page": "2"},
    {"x-has-more": "true"},
])
@pytest.mark.parametrize("which", ["documents", "claims"])
def test_a_list_that_says_there_is_more_is_taken_and_not_called_whole(headers, which):
    answers = lists()
    answers[0 if which == "documents" else 1].headers = headers
    got = site.read_listing(Page(answers))
    assert got["problems"].get("pages") and len(got["profiles"]) == 1


def test_headers_that_say_it_is_whole_pass():
    answers = lists()
    answers[0].headers = {"x-total-count": str(len(DOCUMENTS)),
                          "link": '<https://www.ottonova.de/api/x>; rel="self"'}
    answers[1].headers = {"x-has-more": "false"}
    assert site.read_listing(Page(answers))["profiles"][0]["profile_id"] == PROFILE


def test_documents_and_claims_for_different_profiles_are_refused():
    answers = [listed(PROFILE, "documents", DOCUMENTS), listed(OTHER, "claims", CLAIMS)]
    with pytest.raises(site.ListUnread):
        site.read_listing(Page(answers), timeout_ms=500)


def test_a_profile_with_one_of_its_lists_is_left_and_the_complete_one_is_taken():
    answers = lists() + [listed(OTHER, "documents", DOCUMENTS)]
    got = site.read_listing(Page(answers))
    assert [p["profile_id"] for p in got["profiles"]] == [PROFILE]
    assert got["problems"] == {"profiles": 1}


@pytest.mark.parametrize("gone", ["type", "category"])
def test_a_document_that_lost_what_kind_it_is_is_left_and_named(gone):
    broken = {k: v for k, v in doc(1).items() if k != gone}
    report = {}
    assert [d["document_id"] for d in site.settlements([broken, doc(2)], report)] == [ident(2)]
    assert report["unrecognized"] == 1
    site.settlements([{**doc(1), gone: None}], report)
    assert report["unrecognized"] == 1


def test_a_document_of_the_customers_with_no_type_is_not_a_settlement():
    mine = {k: v for k, v in doc(6, category="from_customer").items() if k != "type"}
    assert site.settlements([mine]) == []


def test_a_claim_that_is_no_record_refuses_the_list():
    with pytest.raises(site.ListUnread):
        site.claim_links(["x"], DOCUMENTS)
    with pytest.raises(site.ListUnread):
        site.claim_links([{"resolution_documents": "abc"}], DOCUMENTS)


def test_a_refused_list_writes_nothing_to_discovery(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    broken = [{**doc(1), "id": ""}]
    monkeypatch.setattr(app, "page", lambda: Page(lists(broken)))
    monkeypatch.setattr(app, "check_session", lambda page: None)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert app.discovery.data == {}
    note = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
    assert note.get("complete") is False


# -- the key ---------------------------------------------------------------

def test_a_listed_settlement_with_no_id_is_refused_before_any_key():
    with pytest.raises(site.ListUnread):
        site.settlements([{**doc(1), "id": ""}])


def test_the_key_is_the_id():
    assert app_mod.Document(category="Statement", document_id=ident(1)).key.endswith(ident(1))


# -- what the reports keep -------------------------------------------------

def make_app(tmp_path, *flags):
    config = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    config.update({"owner": "Dana Example", "output_dir": str(tmp_path / "out"),
                   "delay_min_seconds": 0, "delay_max_seconds": 0})
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(config), encoding="utf-8")
    args = app_mod.build_parser().parse_args(["--config", str(cfg), *flags])
    return app_mod.App(args)


class Survey(Page):
    """A signed-in documents page showing family members' names."""

    def __init__(self):
        super().__init__([])
        self.url = f"{BASE}/web-app/document/{PROFILE}/{ident(1)}"

    def wait_for_timeout(self, _ms):
        pass

    def title(self):
        return "Bill May Dokumente"

    def locator(self, selector):
        names = ["Bill", "May", "Leistungsabrechnung Bill"]
        return SimpleNamespace(all_inner_texts=lambda: names, count=lambda: 0)

    def get_by_role(self, role):
        names = ["Bill", "May", "Dokumente"]
        item = lambda i: SimpleNamespace(inner_text=lambda timeout=0: names[i],
                                         get_attribute=lambda _n: "")
        return SimpleNamespace(count=lambda: len(names), nth=item)


def test_the_survey_is_counts_and_fixed_labels_only():
    text = json.dumps(site.survey(Survey(), dwell_ms=0))
    for word in ("Bill", "May", "Dokumente", "Leistungsabrechnung", PROFILE, ident(1)):
        assert word not in text
    summary = site.survey(Survey(), dwell_ms=0)["pages"][0]
    assert summary["page"] == "one document"
    assert summary["headings"] == 3 and summary["controls"]["button"] == 3


def test_diagnose_writes_and_prints_no_name(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--diagnose")
    page = Survey()
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(site, "collect_documents", lambda *a, **k: [])
    app.cmd_diagnose()
    written = (app.paths.diagnostics / "diagnose-documents.json").read_text(encoding="utf-8")
    shown = capsys.readouterr().out
    for text in (written, shown):
        for word in ("Bill", "May", "Dokumente", PROFILE, ident(1), str(tmp_path)):
            assert word not in text, word


def test_the_pilot_report_keeps_document_details_out_of_the_run_output(tmp_path, capsys):
    app = make_app(tmp_path, "--pilot")
    one = app_mod.Document(category="Statement", summary="Statement 2026-001",
                           title="Invented treatment", date="2026-01-02",
                           document_id=ident(1), profile_id=PROFILE)
    app.progress.update(one.key, dict(one.to_dict(), state="Failed",
                                      notes="Invented invoice.pdf"),
                        save=False)
    app._pilot_report([one])
    shown = capsys.readouterr().out
    assert "Needs attention" in shown
    assert "  ! Settlement 1. Download did not complete." in shown.split("Needs attention")[-1]
    for private in (one.title, one.date, one.document_id, "Invented invoice.pdf"):
        assert private not in shown


def test_a_saved_settlement_is_counted_without_printing_its_name_or_date(
        tmp_path, monkeypatch, capsys):
    from paperpull_core.testkit import text_pdf

    app = make_app(tmp_path, "--pilot")
    one = app_mod.Document(category=storage.STATEMENT, summary="Statement",
                           kind_words="Service settlement", title="Invented treatment",
                           date="2026-01-02", document_id=ident(1), profile_id=PROFILE)
    pdf = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(1)}/aggregate-pdf"
    page = Page([Response(pdf, body=text_pdf(["Leistungsabrechnung 2026/001"]))])
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(app_mod.pdf_reader, "page_texts",
                        lambda *a, **k: ["Leistungsabrechnung 2026/001"])
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda *a: SimpleNamespace(ok=True, size_bytes=13, page_count=1))
    app.stats["mode"] = "pilot"
    app.process([one])
    app._pilot_report([one])
    app.write_run_summary()
    saved = app.progress.get(one.key)
    assert Path(saved["pdf_path"]).is_file()
    listed = (app.paths.root / "new-this-run.txt").read_text(encoding="utf-8")
    assert saved["pdf_filename"] in listed
    shown = capsys.readouterr().out
    assert "1 NEW file(s)" in shown
    summary = app.paths.run_summary.read_text(encoding="utf-8")
    for private in (one.title, one.date, saved["pdf_filename"], "2026-001"):
        assert private not in shown
        assert private not in summary


def test_dry_run_and_verify_report_counts_without_document_details(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--dry-run")
    one = app_mod.Document(category=storage.STATEMENT, summary="Invented treatment",
                           date="2026-01-02")
    app.process([one], dry_run=True)
    app.index_csv.append_rows([{"PDF Full Path": "invented-invoice.pdf",
                                "PDF Filename": "invented-invoice.pdf"}])
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda *a: SimpleNamespace(ok=False, reason="invented-invoice.pdf"))
    app.cmd_verify()
    shown = capsys.readouterr().out
    assert "DRY RUN" in shown and "1 problem(s)" in shown
    for private in (one.summary, one.date, "invented-invoice.pdf"):
        assert private not in shown


def test_the_failure_file_and_survey_are_never_made_from_a_tab_off_the_site(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--diagnose")
    off = Page([])
    off.url = "https://elsewhere.example/sign-in"
    app._work_page = off
    got = {}
    monkeypatch.setattr(app_mod.failure, "write_survey", lambda *a, **k: got.update(k))
    app.write_survey()
    # The tab goes to the shared check, which reads it only on ottonova's
    # site and writes in the survey that it was not read and why (#453).
    assert got["page"] is off and got["journal"] is None
    assert got["is_safe_url"] is site.is_safe_url and not site.is_safe_url(off.url)
    app._work_page = Survey()
    app.write_survey()
    assert got["page"] is not None


def test_the_survey_of_a_tab_off_the_site_says_it_was_not_read(tmp_path):
    app = make_app(tmp_path, "--diagnose")
    off = Page([])
    off.url = "https://elsewhere.example/sign-in"
    app._work_page = off
    app.write_survey()
    (written,) = app.paths.diagnostics.glob("survey-*.json")
    report = json.loads(written.read_text(encoding="utf-8"))
    assert off.read == [] and "page" not in report and "selectors" not in report
    assert report["extra"] == {"tab_off_the_providers_site": True,
                               "page_not_read": "the tab was not at an address this app reads"}


def test_diagnose_after_a_stop_off_the_site_reads_nothing_of_that_tab(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--diagnose")
    page = Page(lists(), hops=["https://elsewhere.example/hop"])
    page.url = f"{BASE}/web-app/document"
    app._work_page = page
    monkeypatch.setattr(app, "page", lambda: page)
    app.cmd_diagnose()
    # The page was read while it was on the site, and never once its tab was
    # sent off it, by the survey Diagnose asks the core for or any other read.
    page.url = "https://elsewhere.example/sign-in"
    before = len(page.read)
    app.write_survey()
    assert len(page.read) == before
    out = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text(encoding="utf-8"))
    assert out["collected"] == 0 and out["collect_error"] == "SessionExpired"


# -- Rename ----------------------------------------------------------------

def test_rename_names_a_file_by_the_number_its_download_learned(tmp_path, monkeypatch, capsys):
    """The listing's summary has no number, the saved record has it. Rename
    reads the saved one."""
    from paperpull_core.testkit import StrictDelivery
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, "--all")
    pdf = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(1)}/aggregate-pdf"
    page = Page([Response(pdf, body=b"%PDF-mine")])
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(app_mod.pdf_reader, "page_texts",
                        lambda *a, **k: ["Leistungsabrechnung 2026/001"])
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda *a: SimpleNamespace(ok=True, size_bytes=9, page_count=1))
    one = app_mod.Document(category="Statement", summary="Statement",
                           kind_words="Service settlement", date="2026-01-02",
                           document_id=ident(1), profile_id=PROFILE)
    app.discovery.update(one.key, one.to_dict(), save=False)
    app.process([one])
    saved = app.progress.get(one.key)
    assert saved["summary"] == "2026-001"
    # Discovery and the saved record now differ.
    app.discovery.update(one.key, {"summary": "Statement", "order_number": ""}, save=False)
    app.progress.save()
    app.discovery.save()
    capsys.readouterr()
    app.args.apply = True
    app.cmd_rename()
    assert "Every file is already named" in capsys.readouterr().out
    assert (Path(saved["pdf_path"])).is_file()


def test_an_applied_rename_refreshes_the_settlement_index(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--rename", "--apply")
    calls = []
    monkeypatch.setattr(app_mod.renaming, "run_for", lambda *a, **k: calls.append(k))
    monkeypatch.setattr(app, "write_settlement_index", lambda: calls.append("index"))
    app.cmd_rename()
    assert calls[0]["as_saved"] == ("summary",) and calls[1] == "index"
    calls.clear()
    app.args.apply = False
    app.cmd_rename()
    assert "index" not in calls


def test_rename_under_the_panel_reports_counts_without_file_names(tmp_path, monkeypatch, capsys):
    from paperpull_core.run_reporting import MARK_ENV

    app = make_app(tmp_path, "--rename", "--apply")
    monkeypatch.setenv(MARK_ENV, "f" * 32)
    original = app.paths.folder_for(storage.STATEMENT) / "Invented settlement.pdf"
    original.write_bytes(b"%PDF-invented")
    one = app_mod.Document(category=storage.STATEMENT, summary="2026-001",
                           date="2026-01-02", document_id=ident(1), profile_id=PROFILE)
    one.pdf_path, one.pdf_filename = str(original), original.name
    app._record(one, app_mod.State.COMPLETED)
    app._write_row(one, "Downloaded", "Completed")
    app.args.apply = False
    app.cmd_rename()
    assert capsys.readouterr().out.strip() == "Proposed changes for 1 file(s)."
    assert original.is_file()

    app.args.apply = True
    app.cmd_rename()
    record = app.progress.get(one.key)
    assert not original.exists() and Path(record["pdf_path"]).is_file()
    shown = capsys.readouterr().out
    assert "1 file(s)" in shown
    assert original.name not in shown and record["pdf_filename"] not in shown

    app.args.apply = False
    app.cmd_rename()
    assert capsys.readouterr().out.strip() == "No changes proposed."


@pytest.mark.parametrize("move", [False, True])
def test_an_empty_preview_under_the_panel_says_there_are_no_changes(
        tmp_path, monkeypatch, capsys, move):
    from paperpull_core.run_reporting import MARK_ENV

    app = make_app(tmp_path, "--rename")
    monkeypatch.setenv(MARK_ENV, "f" * 32)
    if move:
        monkeypatch.setenv(app_mod.renaming.MOVE_DOCUMENTS_ENV, "1")
    app.cmd_rename()
    assert capsys.readouterr().out.strip() == "No changes proposed."


def test_the_settlement_index_follows_a_renamed_file(tmp_path):
    app = make_app(tmp_path, "--rename", "--apply")
    one = app_mod.Document(category="Statement", summary="Statement", date="2026-01-02",
                           document_id=ident(1), profile_id=PROFILE, claims=[],
                           kind_words="Service settlement", order_number="2026-001")
    app.discovery.update(one.key, one.to_dict(), save=False)
    app.progress.update(one.key, dict(one.to_dict(), pdf_filename="old.pdf"), save=False)
    app.write_settlement_index()
    index = app.paths.root / storage.SETTLEMENT_INDEX_NAME
    assert "old.pdf" in index.read_text(encoding="utf-8")
    app.progress.update(one.key, {"pdf_filename": "new.pdf"}, save=False)
    app.write_settlement_index()
    assert "new.pdf" in index.read_text(encoding="utf-8")


# -- the person's own sign-in ----------------------------------------------

class Routed(Page):
    """A tab that holds routes the way a browser does, so what a request
    meets can be asked while a run waits."""

    def unroute_all(self, behavior=None):
        self.routes.clear()

    def send(self, method, path):
        """"sent" or "aborted", as the tab's routes decide."""
        done = []
        route = SimpleNamespace(request=Request(BASE + path, main=False, method=method),
                                abort=lambda *a: done.append("aborted"),
                                fallback=lambda: done.append("sent"),
                                continue_=lambda: done.append("sent"))
        if not self.routes:
            return "sent"
        self.routes[-1][1](route)
        return done[0]


def test_the_persons_own_sign_in_goes_through_and_the_guard_is_back_after(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--discover")
    page = Routed([])
    page.url = f"{BASE}/auth-app/auth/login"       # the session has ended
    site.block_writes(page)
    app._work_page = page
    during = {}

    def person_signs_in(prompt):
        during["sign_in"] = page.send("POST", "/api/auth/login")
        during["read_mark"] = page.send("PATCH", f"/api/customer/documents/{ident(1)}/read")
        page.url = f"{BASE}/web-app/timeline"        # they are in
        return ""

    monkeypatch.setattr(app_mod.browser_launcher, "ask_or_none", person_signs_in)
    app.check_session(page)
    assert during["sign_in"] == "sent"       # the page's own sign-in is not stopped
    assert page.send("POST", "/api/auth/login") == "aborted"       # and the guard is back
    assert page.send("PATCH", f"/api/customer/documents/{ident(1)}/read") == "aborted"
    assert page.send("GET", "/api/customer/customer/x") == "sent"
    assert len(page.routes) == 1


def test_the_guard_is_back_when_there_is_no_console_to_wait_at(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--discover")
    page = Routed([])
    page.url = f"{BASE}/auth-app/auth/login"
    site.block_writes(page)
    monkeypatch.setattr(app_mod.browser_launcher, "ask_or_none", lambda prompt: None)
    with pytest.raises(SystemExit):
        app.check_session(page)
    assert page.send("PATCH", f"/api/customer/documents/{ident(1)}/read") == "aborted"


# -- more of a list, and kinds the app does not know -----------------------

def with_headers(answers, **headers):
    answers[0].headers = headers
    return answers


def test_a_second_request_for_a_page_of_a_list_makes_it_not_whole():
    for query in ("?page=2", "?offset=50", "?cursor=abc", "?limit=10&skip=10"):
        answers = lists() + [Response(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents{query}",
                                      [doc(9)])]
        got = site.read_listing(Page(answers))
        assert got["problems"].get("pages") and len(got["profiles"]) == 1


def test_a_query_that_asks_for_no_part_of_a_list_is_let_be():
    answers = lists() + [Response(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents?lang=de",
                                  [doc(9)])]
    assert site.read_listing(Page(answers))["profiles"][0]["profile_id"] == PROFILE


def test_a_second_answer_that_differs_makes_it_not_whole():
    answers = lists() + [lists([doc(1)])[0]]
    got = site.read_listing(Page(answers))
    assert got["problems"].get("doubt")


def test_a_second_answer_that_is_the_same_is_one_list():
    answers = lists() + lists()
    assert len(site.read_listing(Page(answers))["profiles"][0]["documents"]) == len(DOCUMENTS)


@pytest.mark.parametrize("headers,whole", [
    ({"x-total-pages": "1"}, True),
    ({"X-Total-Pages": "1"}, True),
    ({"x-total-pages": "0"}, False),
    ({"x-current-page": "2"}, False),
    ({"x-current-page": "1", "x-total-pages": "1"}, True),
    ({"x-total-pages": "2"}, False),
    ({"x-page-count": "3"}, False),
    ({"x-total-pages": "one"}, False),
    ({"x-pagination": json.dumps({"total_pages": 1, "total": len(DOCUMENTS)})}, True),
    ({"x-pagination": json.dumps({"total_pages": 1, "has_next": True})}, False),
    ({"x-pagination": json.dumps({"total_pages": 2})}, False),
    ({"x-pagination": json.dumps({"total_pages": 0})}, False),
    ({"x-pagination": json.dumps({"total_pages": 1, "current_page": 2})}, False),
    ({"x-pagination": json.dumps({"total_pages": 1, "current_page": 1})}, True),
    ({"x-pagination": "not json"}, False),
])
def test_a_page_count_is_compared_and_not_just_seen(headers, whole):
    answers = with_headers(lists(), **headers)
    got = site.read_listing(Page(answers))
    assert (not got["problems"]) is whole
    assert len(got["profiles"]) == 1


def test_a_settlement_filed_under_a_new_type_is_left_and_named():
    report = {}
    assert site.settlements([doc(1, kind="benefits-letter.pdf")], report) == []
    assert report == {"unrecognized": 1, "types": {"benefits-letter.pdf": 1}}


def test_a_settlement_filed_under_another_category_is_left_and_named():
    report = {}
    assert site.settlements([doc(1, category="from_ottonova")], report) == []
    assert report["unrecognized"] == 1


def test_a_kind_nobody_knows_is_counted_and_known_ones_are_not():
    report = {}
    odd = {**doc(7, kind="invoice-reminder.pdf"), "name": "Mahnung"}
    found = site.settlements(DOCUMENTS + [odd, odd], report)
    assert len(found) == 3 and report["unrecognized"] == 2
    assert report["types"] == {"invoice-reminder.pdf": 2}
    report = {}
    site.settlements(DOCUMENTS, report)
    assert report["unrecognized"] == 0


def test_an_unknown_kind_is_counted_without_its_name(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--discover")
    odd = {**doc(7, kind="settlement-2026-05-05.pdf"), "name": "Leistungsabrechnung"}
    monkeypatch.setattr(app, "page", lambda: Page(lists(DOCUMENTS + [odd])))
    monkeypatch.setattr(app, "check_session", lambda page: None)
    app.cmd_discover()
    with pytest.raises(SystemExit) as stopped:
        app._finish_listing()
    said = capsys.readouterr().out
    assert type(stopped.value).__name__ == "ListNotRead"      # never Resume, the panel offers Get new
    assert "1 document(s) of a kind this app does not know were left" in said
    assert "2026-05-05" not in said and "2026-01-02" not in said
    assert "Resume" not in said and "family member" not in said
    assert len(app.discovery.data) == 3                         # the known ones were taken
    note = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
    assert note.get("complete") is False
    assert app.stats["unrecognized_types"] == 1
    failure = next(app.paths.diagnostics.glob("*fail*.json"))
    kept = failure.read_text(encoding="utf-8")
    assert "2026-05-05" not in kept


def test_no_unknown_kind_leaves_the_list_whole(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--discover")
    monkeypatch.setattr(app, "page", lambda: Page(lists()))
    monkeypatch.setattr(app, "check_session", lambda page: None)
    app.cmd_discover()
    assert json.loads(app.paths.last_listing.read_text(encoding="utf-8")).get("complete") is True


# -- answers that come late ------------------------------------------------

def test_a_dependents_list_that_comes_late_is_heard_and_paired_with_its_claims():
    late = [(4, listed(OTHER, "documents", [doc(21, created="2026-05-05T10:00:00+00:00")])),
            (6, listed(OTHER, "claims", []))]
    page = Page(lists(), late=late)
    got = site.read_listing(page)
    assert [p["profile_id"] for p in got["profiles"]] == [PROFILE, OTHER]
    found = site.collect_documents(Page(lists(), late=late))
    assert {d["profile_id"] for d in found} == {PROFILE, OTHER}
    assert found[0]["document_id"] == ident(21)


def test_a_dependents_documents_with_no_claims_answer_are_left_and_the_main_profile_taken():
    late = [(4, listed(OTHER, "documents", [doc(21)]))]
    got = site.read_listing(Page(lists(), late=late))
    assert [p["profile_id"] for p in got["profiles"]] == [PROFILE]
    assert got["problems"] == {"profiles": 1}


def test_a_further_page_that_comes_late_makes_the_list_not_whole():
    next_page = Response(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents?page=2",
                         [doc(9)])
    got = site.read_listing(Page(lists(), late=[(5, next_page)]))
    assert got["problems"].get("pages")


def test_a_different_answer_that_comes_late_makes_the_list_not_whole():
    again = lists([doc(1)])[0]
    got = site.read_listing(Page(lists(), late=[(8, again)]))
    assert got["problems"].get("doubt")


def test_an_answer_later_than_the_quiet_time_is_not_waited_for():
    """The limit: 3 seconds of quiet, 15 seconds at the most."""
    late = [(60, listed(OTHER, "documents", [doc(21)]))]
    got = site.read_listing(Page(lists(), late=late))
    assert len(got["profiles"]) == 1


def test_the_wait_ends_by_the_quiet_time_not_the_whole_timeout():
    page = Page(lists())
    site.read_listing(page)
    assert page.waits == site.QUIET_MS // 250


def test_only_empty_lists_say_the_account_may_have_no_documents_yet():
    with pytest.raises(site.ListUnread) as stopped:
        site.read_listing(Page(lists([], [])))
    assert stopped.value.kind == "empty"


def test_a_page_that_gave_one_list_only_has_no_complete_profile():
    page = Page(lists()[:1])
    page.url = f"{BASE}/web-app/document"
    with pytest.raises(site.ListUnread) as stopped:
        site.read_listing(page, timeout_ms=500)
    assert stopped.value.kind == "profiles"


@pytest.mark.parametrize("kind,words", [
    ("profiles", "whose list is"), ("pages", "more than one part"),
    ("empty", "may have no"), ("slow", "did not answer with both lists in time"),
    ("other", "not what this")])
def test_each_kind_of_unread_list_says_what_happened_and_what_to_do(tmp_path, capsys, kind, words):
    app = make_app(tmp_path)

    def stop():
        raise site.ListUnread("x", kind)

    with pytest.raises(SystemExit):
        app._read_site(stop)
    said = " ".join(capsys.readouterr().out.split())
    assert words in said and "Nothing was taken from it" in said
    assert "run" in said.lower() or "reload" in said.lower()


# -- login, the first check, the tab left open -----------------------------

def test_login_stops_in_the_normal_way_for_a_list_it_cannot_classify(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--login")
    broken = [{**doc(1), "id": ""}]
    monkeypatch.setattr(app, "page", lambda: Page(lists(broken)))
    with pytest.raises(SystemExit) as out:
        app.cmd_login()
    assert out.value.code == 1
    assert "Nothing was taken from it" in capsys.readouterr().out
    assert app.stats["failed"] == 1


def test_login_counts_what_it_read(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--login")
    monkeypatch.setattr(app, "page", lambda: Page(lists()))
    monkeypatch.setattr(app, "close", lambda: None)
    app.cmd_login()
    assert f"lists {len(DOCUMENTS)} documents, 3 of them settlements" in capsys.readouterr().out


def test_an_expired_session_at_the_start_says_run_the_same_command_again(
        tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--discover")
    page = Routed([])
    page.url = f"{BASE}/auth-app/auth/login"
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(app_mod.browser_launcher, "ask_or_none", lambda prompt: None)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = capsys.readouterr().out
    assert "run the same command again" in said and "Resume" not in said


class Closable(Routed):
    def __init__(self, url):
        super().__init__([])
        self.url, self.closed, self.events = url, False, []

    def is_closed(self):
        return self.closed

    def goto(self, url, **_):
        self.events.append(("goto", bool(self.routes)))
        self.url = url

    def unroute_all(self, behavior=None):
        self.events.append(("unroute", False))
        self.routes.clear()


DOCUMENT_PAGE = f"{BASE}/web-app/document/{PROFILE}/{ident(1)}"


def test_the_persons_tab_leaves_its_document_with_the_guard_on_before_it_comes_off(tmp_path):
    app = make_app(tmp_path)
    page = Closable(DOCUMENT_PAGE)
    site.block_writes(page)
    app._work_page, app._cdp_mode = page, True
    app.close()
    assert page.events == [("goto", True), ("unroute", False)]
    assert page.url == site.URLS["documents"]


def test_a_tab_the_run_opened_is_closed_with_the_guard_still_on(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    page = Closable(DOCUMENT_PAGE)
    site.block_writes(page)
    app._work_page, app._cdp_mode = page, True
    closed = []
    monkeypatch.setattr(app_mod.tabs, "is_own", lambda tab: True)
    monkeypatch.setattr(app_mod.closing_tabs, "close_tab",
                        lambda tab: closed.append(bool(tab.routes)))
    app.close()
    assert closed == [True]


def test_a_wait_at_a_challenge_has_no_document_page_open_underneath(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    page = Closable(DOCUMENT_PAGE)
    site.block_writes(page)
    seen = {}

    def person(prompt):
        seen["url"], seen["guard"] = page.url, bool(page.routes)
        return ""

    monkeypatch.setattr(app_mod.browser_launcher, "ask_or_none", person)
    with app._the_persons_turn(page):
        app_mod.browser_launcher.ask_or_none("x")
    assert seen == {"url": site.URLS["documents"], "guard": False}
    assert page.events[0] == ("goto", True)       # left the document with the guard on
    assert page.routes                              # and back on after


def test_a_family_member_is_paired_with_their_own_claims_in_the_index():
    mine = [doc(1), doc(6, category="from_customer")]
    theirs = [doc(2), doc(7, category="from_customer")]
    claims_mine = [{"id": ident(100), "status": "paid", "initiating_document_id": ident(6),
                    "resolution_documents": [ident(1)]}]
    claims_theirs = [{"id": ident(101), "status": "paid", "initiating_document_id": ident(7),
                      "resolution_documents": [ident(2)]}]
    answers = [listed(PROFILE, "documents", mine), listed(PROFILE, "claims", claims_mine),
               listed(OTHER, "documents", theirs), listed(OTHER, "claims", claims_theirs)]
    found = {d["document_id"]: d for d in site.collect_documents(Page(answers))}
    assert found[ident(1)]["claims"][0]["claim_id"] == ident(100)
    assert found[ident(2)]["claims"][0]["claim_id"] == ident(101)
    assert found[ident(2)]["profile_id"] == OTHER
    assert site.document_url(OTHER, ident(2)).endswith(f"{OTHER}/{ident(2)}")


# -- one rule: what is complete is taken, the rest is said ------------------

def _record(app, **kw):
    one = {"document_id": ident(1), "date": "2026-01-02", "title": "x", "profile_id": PROFILE,
           "kind_words": "Service settlement", "claims": [{"claim_id": ident(100), "status": "paid"}]}
    one.update(kw)
    return app._record_document(one)


def test_one_id_under_two_profiles_is_two_records_each_with_its_own_claims(tmp_path):
    app = make_app(tmp_path, "--discover")
    app._list_problems = {}
    assert _record(app) == 1
    assert _record(app, profile_id=OTHER, claims=[{"claim_id": ident(101), "status": "paid"}]) == 1
    recs = sorted(app.discovery.data.values(), key=lambda r: r["profile_id"])
    assert [r["profile_id"] for r in recs] == [PROFILE, OTHER]
    assert [r["claims"][0]["claim_id"] for r in recs] == [ident(100), ident(101)]
    assert app._list_problems == {}
    # and each one is found again as itself
    assert _record(app) == 0 and _record(app, profile_id=OTHER) == 0 and len(app.discovery.data) == 2


def test_a_stored_record_without_a_profile_keeps_its_old_key_and_is_not_fetched_again(tmp_path):
    app = make_app(tmp_path, "--discover")
    old = app_mod.Document(category="Statement", document_id=ident(1), date="2026-01-02")
    app.discovery.update(old.key, {**old.to_dict(), "profile_id": "", "state": "discovered"}, save=False)
    assert old.key == f"Statement:{ident(1)}"
    assert _record(app) == 0 and list(app.discovery.data) == [old.key]


@pytest.mark.parametrize("by_profile", [False, True])
def test_a_minimal_history_keeps_a_shared_id_with_its_own_profile(tmp_path, by_profile):
    sys.path.insert(0, str(APP.parents[1] / "tools"))
    try:
        import migrate
    finally:
        sys.path.pop(0)

    def install(root):
        root.mkdir()
        folder = root / "ottonova"
        folder.mkdir()
        shutil.copyfile(APP / "storage.py", folder / "storage.py")
        (folder / "ottonova_docs.py").touch()
        return make_app(folder, "--discover")

    old, new = tmp_path / "old", tmp_path / "new"
    source = install(old)
    install(new)
    one = app_mod.Document(category=storage.STATEMENT, document_id=ident(1),
                           profile_id=PROFILE, href=site.document_url(PROFILE, ident(1)),
                           title="Invented treatment", by_profile=by_profile)
    source.progress.update(one.key, dict(one.to_dict(), downloaded_ok=True, state="Completed",
                                        pdf_path=str(source.paths.root / "Invented settlement.pdf")))
    archive = tmp_path / "history.zip"
    assert migrate.export(old, archive, minimal=True) == 0
    assert migrate.do_import(archive, new, assume_yes=True) == 0
    app = app_mod.App(app_mod.build_parser().parse_args(
        ["--config", str(new / "ottonova" / "config.json"), "--discover"]))
    imported = app.progress.get(one.key)
    assert imported and not {"profile_id", "href", "title"} & imported.keys()

    if by_profile:
        _record(app)
        _record(app, profile_id=OTHER, claims=[{"claim_id": ident(101)}])
    else:
        _record(app, profile_id=OTHER, claims=[{"claim_id": ident(101)}])
        _record(app)
    by_profile = {d.profile_id: app._already_done(d) for d in app._select()}
    assert by_profile == {PROFILE: True, OTHER: False}
    app.write_settlement_index()
    with (app.paths.root / storage.SETTLEMENT_INDEX_NAME).open(encoding="utf-8") as index:
        files = {r["Claim ID"]: r["Settlement File"] for r in csv.DictReader(index)}
    assert files == {ident(100): "Invented settlement.pdf", ident(101): ""}


def test_an_old_minimal_history_without_an_owner_is_never_given_to_a_profile(tmp_path):
    app = make_app(tmp_path, "--discover")
    key = f"Statement:{ident(1)}"
    saved = {"state": "Completed", "downloaded_ok": True, "pdf_path": "Invented settlement.pdf"}
    app.progress.update(key, saved)
    _record(app, profile_id=OTHER)
    _record(app)
    assert {d.profile_id for d in app._select()} == {PROFILE, OTHER}
    assert not any(app._already_done(d) for d in app._select())
    assert key not in app.discovery.data
    assert {k: app.progress.get(key)[k] for k in saved} == saved
    assert not app.progress.get(key).get("profile_id")


def test_the_same_id_under_two_profiles_stays_two_documents_in_one_listing():
    answers = [listed(PROFILE, "documents", [doc(1)]), listed(PROFILE, "claims", []),
               listed(OTHER, "documents", [doc(1)]),
               listed(OTHER, "claims", [{"id": ident(101), "status": "paid",
                                          "resolution_documents": [ident(1)]}])]
    report = {}
    found = site.collect_documents(Page(answers), report=report)
    by = {d["profile_id"]: d for d in found}
    assert len(found) == 2 and by[PROFILE]["claims"] == [] and by[OTHER]["claims"][0]["claim_id"] == ident(101)
    assert not report["problems"]


def test_a_pdf_is_taken_only_from_the_profile_being_opened(tmp_path):
    other = f"{BASE}/api/customer/customer/profiles/{OTHER}/documents/{ident(1)}/aggregate-pdf"
    page = Page([Response(other, body=b"%PDF-theirs")])
    assert not site.download_document(page, PROFILE, ident(1), tmp_path / "a.pdf", timeout_ms=300)
    assert not (tmp_path / "a.pdf").exists()


def test_a_run_takes_only_what_this_runs_list_confirmed(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--discover")
    both = [listed(PROFILE, "documents", [doc(1)]), listed(PROFILE, "claims", []),
            listed(OTHER, "documents", [doc(2)]), listed(OTHER, "claims", [])]
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app, "page", lambda: Page(both))
    app.cmd_discover()
    assert len(app._select()) == 2
    broken = both[:3] + [listed(OTHER, "claims", [], status=503)]
    monkeypatch.setattr(app, "page", lambda: Page(broken))
    app.cmd_discover()
    assert [d.profile_id for d in app._select()] == [PROFILE]
    assert len(app.discovery.data) == 2                      # the other waits, it is not forgotten


def test_resume_after_a_partial_list_checks_profiles_and_indexes_what_it_saves(
        tmp_path, monkeypatch):
    from paperpull_core.run_reporting import ListNotRead

    app = make_app(tmp_path, "--discover")
    both = [listed(PROFILE, "documents", [doc(1)]), listed(PROFILE, "claims", CLAIMS),
            listed(OTHER, "documents", [doc(2)]), listed(OTHER, "claims", [])]
    monkeypatch.setattr(app, "page", lambda: Page(both))
    app.cmd_discover()
    broken = both[:3] + [listed(OTHER, "claims", [], status=503)]
    monkeypatch.setattr(app, "page", lambda: Page(broken))
    app.cmd_discover()

    app = make_app(tmp_path, "--resume")
    page = Page(broken)
    monkeypatch.setattr(app, "page", lambda: page)
    got = []

    def download(_page, one, _name):
        got.append(one.profile_id)
        one.pdf_filename = "Invented settlement.pdf"
        app._record(one, app_mod.State.COMPLETED)

    monkeypatch.setattr(app, "download_one", download)
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    assert page.went
    assert got == [PROFILE]
    result = (app.paths.root / storage.SETTLEMENT_INDEX_NAME).read_text(encoding="utf-8")
    assert "Invented settlement.pdf" in result and ident(100) in result


def test_resume_refreshes_claims_in_the_index_before_stopping_with_no_pdf_pending(
        tmp_path, monkeypatch):
    from paperpull_core.run_reporting import ListNotRead

    app = make_app(tmp_path, "--resume")
    broken = [listed(PROFILE, "documents", [doc(1)]), listed(PROFILE, "claims", CLAIMS),
              listed(OTHER, "documents", [doc(2)]), listed(OTHER, "claims", [], status=503)]
    monkeypatch.setattr(app, "page", lambda: Page(broken))
    app.cmd_discover()
    saved, = app._select()
    saved.pdf_filename = "Invented settlement.pdf"
    app._record(saved, app_mod.State.COMPLETED)
    app.write_settlement_index()
    index = app.paths.root / storage.SETTLEMENT_INDEX_NAME
    old, = csv.DictReader(index.read_text(encoding="utf-8").splitlines())
    assert old["Payout Amount EUR"] == "0.08"

    claims = [dict(CLAIMS[0], resolution_document_details={"disbursement_amount": 12})]
    refreshed = [broken[0], listed(PROFILE, "claims", claims), *broken[2:]]
    app = make_app(tmp_path, "--resume")
    monkeypatch.setattr(app, "page", lambda: Page(refreshed))
    monkeypatch.setattr(app, "process", lambda *a, **kw: pytest.fail("no PDF is pending"))
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    new, = csv.DictReader(index.read_text(encoding="utf-8").splitlines())
    assert new["Payout Amount EUR"] == "0.12"
    assert new["Settlement File"] == saved.pdf_filename


@pytest.mark.parametrize("has_provider_tab", [False, True])
def test_a_persistent_browser_leaves_an_unrelated_tab_alone(tmp_path, monkeypatch, has_provider_tab):
    app = make_app(tmp_path, "--login")
    unrelated, provider, blank = Page([]), Page([]), Page([])
    unrelated.url = "https://elsewhere.example/"
    provider.url = site.URLS["documents"]
    pages = [unrelated, provider] if has_provider_tab else [unrelated]
    app.config.pop("cdp_url")
    app._context = SimpleNamespace(pages=pages, new_page=lambda: blank)
    monkeypatch.setattr(app_mod.App, "requests", property(lambda self: None))
    assert app.page() is (provider if has_provider_tab else blank)
    assert not unrelated.went and not unrelated.routes and not unrelated.read


def test_a_persistent_browser_lets_go_of_a_tab_that_left_the_site(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--login")
    old, blank = Page([]), Page([])
    old.url = "https://elsewhere.example/"
    app.config.pop("cdp_url")
    app._work_page = old
    app._context = SimpleNamespace(pages=[old], new_page=lambda: blank)
    monkeypatch.setattr(app_mod.App, "requests", property(lambda self: None))
    assert app.page() is blank
    assert not old.went and not old.routes and not old.read


def test_a_family_member_that_loads_after_four_seconds_is_heard():
    late = [listed(OTHER, "documents", [doc(21)]), listed(OTHER, "claims", [])]
    got = site.read_listing(Page(lists(), late=[(16, late[0]), (17, late[1])],
                                 asks=[(16, late[0].request), (16, late[1].request)]))
    assert [p["profile_id"] for p in got["profiles"]] == [PROFILE, OTHER]


def test_a_request_with_an_unknown_query_still_names_its_profile():
    ours = lists()
    theirs = [Response(f"{BASE}/api/customer/customer/profiles/{OTHER}/documents?lang=de", [doc(21)]),
              Response(f"{BASE}/api/claim/customer/profiles/{OTHER}/claims?lang=de", [])]
    got = site.read_listing(Page(ours + theirs))
    assert [p["profile_id"] for p in got["profiles"]] == [PROFILE, OTHER]


def test_a_profile_not_there_this_time_but_seen_before_is_said(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--discover")
    both = [listed(PROFILE, "documents", [doc(1)]), listed(PROFILE, "claims", []),
            listed(OTHER, "documents", [doc(2)]), listed(OTHER, "claims", [])]
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app, "page", lambda: Page(both))
    app.cmd_discover()
    monkeypatch.setattr(app, "page", lambda: Page(both[:2]))
    app.cmd_discover()
    assert app._list_problems.get("late") == 1
    with pytest.raises(SystemExit):
        app._finish_listing()
    assert "did not show up this time" in capsys.readouterr().out


class Unreadable(Response):
    def body(self):
        raise RuntimeError("the body was lost")


def test_a_body_that_is_lost_costs_only_its_own_profile():
    lost = Unreadable(f"{BASE}/api/claim/customer/profiles/{OTHER}/claims", [])
    answers = lists() + [listed(OTHER, "documents", [doc(21)]), lost]
    got = site.read_listing(Page(answers))
    assert [p["profile_id"] for p in got["profiles"]] == [PROFILE] and got["problems"].get("other") == 1


def test_one_malformed_claim_costs_only_its_own_profile():
    answers = lists() + [listed(OTHER, "documents", [doc(21)]), listed(OTHER, "claims", ["x"])]
    found = site.collect_documents(Page(answers))
    assert {d["profile_id"] for d in found} == {PROFILE}


def test_a_shorter_retry_never_replaces_the_fullest_answer():
    answers = [listed(PROFILE, "documents", [doc(1)], headers={"x-total-count": "1"}),
               listed(PROFILE, "documents", [], headers={"x-total-count": "1"}),
               listed(PROFILE, "claims", [])]
    got = site.read_listing(Page(answers))
    assert len(got["profiles"][0]["documents"]) == 1 and got["problems"].get("doubt")


def test_the_sign_in_stop_keeps_the_guard_while_a_document_is_still_open(tmp_path):
    app = make_app(tmp_path)
    page = Stuck(DOCUMENT_PAGE)
    site.block_writes(page)
    app._work_page, app._cdp_mode, app._keep_tab = page, True, True
    app.close()
    assert page.routes and ("unroute", False) not in page.events


def test_an_unknown_kind_leaves_only_counts_in_the_shared_file(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--discover")
    odd = {**doc(7, kind="June May.pdf"), "name": "Leistungsabrechnung"}
    monkeypatch.setattr(app, "page", lambda: Page(lists(DOCUMENTS + [odd])))
    monkeypatch.setattr(app, "check_session", lambda page: None)
    app.cmd_discover()
    with pytest.raises(SystemExit):
        app._finish_listing()
    said = capsys.readouterr().out
    assert "June May.pdf" not in said
    kept = next(app.paths.diagnostics.glob("*fail*.json")).read_text(encoding="utf-8").lower()
    assert "june" not in kept and "may" not in kept.replace("maybe", "")
    assert app._kind_counts() == {"kinds": 1, "documents": 1, "named_as_pdf": 1}


def test_the_end_message_names_the_file_only_when_this_run_wrote_one_for_the_list(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--discover")
    odd = {**doc(7, kind="x.pdf"), "name": "Leistungsabrechnung"}
    monkeypatch.setattr(app, "page", lambda: Page(lists(DOCUMENTS + [odd])))
    monkeypatch.setattr(app, "check_session", lambda page: None)
    app.cmd_discover()
    app.stats["failure_files"] = 1                    # an earlier failure this run took the one file
    with pytest.raises(SystemExit):
        app._finish_listing()
    said = capsys.readouterr().out
    assert "attach the file" not in said and "Make the report" in said


def test_a_request_for_a_page_still_open_keeps_the_wait_going_and_is_heard():
    ask = Request(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents?page=2", main=False)
    got = site.read_listing(Page(lists(), asks=[(8, ask)]))      # asked at 2 s, never answered
    assert got["problems"].get("pages") and got["problems"].get("slow") == 1


def test_a_request_still_open_at_the_end_is_not_whole():
    ask = Request(f"{BASE}/api/customer/customer/profiles/{OTHER}/documents", main=False)
    page = Page(lists(), asks=[(2, ask)])
    got = site.read_listing(page)
    assert got["problems"] == {"slow": 1} and len(got["profiles"]) == 1
    assert page.waits >= site.MOST_MS // 250


def test_an_open_request_that_is_answered_in_time_is_taken():
    reply = listed(OTHER, "documents", [doc(21)])
    claims = listed(OTHER, "claims", [])
    page = Page(lists(), late=[(10, reply), (11, claims)],
                asks=[(2, reply.request), (2, claims.request)])
    got = site.read_listing(page)
    assert [p["profile_id"] for p in got["profiles"]] == [PROFILE, OTHER] and not got["problems"]


def test_a_profile_whose_answers_failed_is_not_read_and_is_not_forgotten():
    failures = [listed(OTHER, "documents", [], status=503), listed(OTHER, "claims", [], status=503)]
    got = site.read_listing(Page(lists() + failures))
    assert [p["profile_id"] for p in got["profiles"]] == [PROFILE]
    assert got["problems"] == {"failed": 1}


def test_a_failed_request_is_counted_as_one_that_did_not_read():
    gone = Request(f"{BASE}/api/claim/customer/profiles/{OTHER}/claims", main=False)
    docs = listed(OTHER, "documents", [doc(21)])
    got = site.read_listing(Page(lists() + [docs], failures=[(3, gone)], asks=[(1, gone)]))
    assert got["problems"].get("failed") == 1 and len(got["profiles"]) == 1


def test_a_failure_followed_by_a_good_answer_reads_the_profile():
    bad = [listed(OTHER, "documents", [], status=503)]
    good = [listed(OTHER, "documents", [doc(21)]), listed(OTHER, "claims", [])]
    got = site.read_listing(Page(lists() + bad + good))
    assert [p["profile_id"] for p in got["profiles"]] == [PROFILE, OTHER] and not got["problems"]


def test_a_retry_without_the_warning_does_not_clear_it():
    first = lists()[0]
    first.headers = {"x-total-pages": "2"}
    retry = lists()[0]
    got = site.read_listing(Page([first, retry, lists()[1]]))
    assert got["problems"].get("pages")


class Stuck(Closable):
    """A tab that will not leave its document."""

    def __init__(self, url, blank_works=False):
        super().__init__(url)
        self.blank_works = blank_works

    def goto(self, url, **_):
        self.events.append(("goto", bool(self.routes)))
        if url == "about:blank" and self.blank_works:
            self.url = url


def test_a_tab_that_will_not_leave_its_document_goes_to_a_blank_page_before_the_guard_comes_off(tmp_path):
    app = make_app(tmp_path)
    page = Stuck(DOCUMENT_PAGE, blank_works=True)
    site.block_writes(page)
    app._work_page, app._cdp_mode = page, True
    app.close()
    assert [e[0] for e in page.events] == ["goto", "goto", "unroute"] and page.url == "about:blank"
    assert page.events[1] == ("goto", True)


def test_a_tab_that_will_not_leave_at_all_keeps_the_guard_on_and_says_so(tmp_path, capsys, caplog):
    app = make_app(tmp_path)
    page = Stuck(DOCUMENT_PAGE)
    site.block_writes(page)
    app._work_page, app._cdp_mode = page, True
    app.close()
    assert page.routes and ("unroute", False) not in page.events
    assert "guard was left on" in capsys.readouterr().out


def test_a_tab_the_run_opened_that_will_not_close_is_left_clean_not_live(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    page = Stuck(DOCUMENT_PAGE, blank_works=True)
    site.block_writes(page)
    app._work_page, app._cdp_mode = page, True
    monkeypatch.setattr(app_mod.tabs, "is_own", lambda tab: True)
    monkeypatch.setattr(app_mod.closing_tabs, "close_tab", lambda tab: False)    # the only tab
    app.close()
    assert page.url == "about:blank" and not page.routes


def test_a_wait_never_lifts_the_guard_with_a_document_open(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    page = Stuck(DOCUMENT_PAGE)
    site.block_writes(page)
    seen = {}
    monkeypatch.setattr(app_mod.browser_launcher, "ask_or_none",
                        lambda prompt: seen.update(guard=bool(page.routes)) or "")
    with app._the_persons_turn(page):
        app_mod.browser_launcher.ask_or_none("x")
    assert seen == {"guard": True}


def test_an_expired_sign_in_leaves_the_tab_the_message_points_to(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    page = Closable(f"{BASE}/auth-app/auth/login")
    site.block_writes(page)
    app._work_page, app._cdp_mode = page, True
    app._keep_tab = True
    closed = []
    monkeypatch.setattr(app_mod.tabs, "is_own", lambda tab: True)
    monkeypatch.setattr(app_mod.closing_tabs, "close_tab", lambda tab: closed.append(1))
    app.close()
    assert not closed


def test_the_stop_for_an_expired_sign_in_keeps_the_tab(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--discover")
    monkeypatch.setattr(site, "read_listing", lambda page: (_ for _ in ()).throw(site.SessionExpired("x")))
    with pytest.raises(SystemExit):
        app._read_site(lambda: site.read_listing(None))
    assert app._keep_tab is True


# -- the notes, before any return ------------------------------------------

def test_a_pilot_with_only_unknown_kinds_still_says_so(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--pilot")
    odd = {**doc(7, kind="benefits-letter.pdf"), "name": "Ihr Bescheid"}
    monkeypatch.setattr(app, "page", lambda: Page(lists([odd, doc(6, category="from_customer")])))
    monkeypatch.setattr(app, "check_session", lambda page: None)
    with pytest.raises(SystemExit) as stopped:
        app.cmd_pilot()
    said = capsys.readouterr().out
    assert type(stopped.value).__name__ == "ListNotRead"
    assert "No documents in scope" in said and "of a kind this app does not know were left" in said


def test_a_type_that_is_not_text_is_an_unknown_kind_not_an_error():
    report = {}
    found = site.settlements([{**doc(1), "type": {"code": "STATEMENT"}}, doc(2), {**doc(3), "type": ["x"]}],
                             report)
    assert [d["document_id"] for d in found] == [ident(2)] and report["unrecognized"] == 2


def test_diagnose_reports_the_unknown_kinds_as_counts_and_masked_words(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--diagnose")
    odd = {**doc(7, kind="settlement-2026-05-05.pdf"), "name": "x"}
    page = Survey()
    page.responses = lists(DOCUMENTS + [odd])
    page.hops = ()
    monkeypatch.setattr(app, "page", lambda: page)
    app.cmd_diagnose()
    out = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text(encoding="utf-8"))
    assert out["list"]["unrecognized"] == 1
    assert "2026-05-05" not in json.dumps(out)


@pytest.mark.parametrize("kind", ["profiles", "pages", "empty", "slow", "other"])
def test_no_message_suggests_choosing_a_family_member_or_resume(kind):
    said = " ".join(app_mod.LIST_UNREAD[kind][0]).lower()
    assert "family member" not in said and "resume" not in said


def test_an_unread_list_stops_so_the_panel_offers_get_new_never_resume(tmp_path, capsys):
    app = make_app(tmp_path, "--discover")
    app._listing_before = None          # this run's listing was noted as begun
    with pytest.raises(SystemExit) as stopped:
        app._read_site(lambda: (_ for _ in ()).throw(site.ListUnread("x", "slow")))
    assert type(stopped.value).__name__ == "ListNotRead"
    assert "Resume" not in capsys.readouterr().out


# -- the contributor's plain case, from the first read to the index --------

def test_one_profile_with_both_lists_runs_from_start_to_finish_with_its_index(tmp_path, monkeypatch, capsys):
    from paperpull_core.testkit import StrictDelivery
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, "--all")
    pdfs = {n: Response(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(n)}/aggregate-pdf",
                        body=b"%PDF-" + bytes([n])) for n in (1, 2, 3)}

    class Tab(Page):
        def goto(self, url, **kw):
            self.went.append(url)
            if url == site.URLS["documents"]:
                self.responses = lists()
            else:
                self.responses = [pdfs[n] for n in (1, 2, 3) if ident(n) in url]
            super().goto(url, **kw)

    page = Tab([])
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(app, "check_session", lambda p: None)
    monkeypatch.setattr(app_mod.pdf_reader, "page_texts",
                        lambda path, pages=1: [f"Leistungsabrechnung 2026/00{path.name[-5]}"] if False
                        else ["Leistungsabrechnung 2026/001"])
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda *a: SimpleNamespace(ok=True, size_bytes=9, page_count=1))
    app.cmd_run("all")
    assert json.loads(app.paths.last_listing.read_text(encoding="utf-8")).get("complete") is True
    done = [r for r in app.progress.data.values() if r.get("state") == "Completed"]
    assert len(done) == 3
    index = (app.paths.root / storage.SETTLEMENT_INDEX_NAME).read_text(encoding="utf-8")
    assert ident(100) in index and index.count("\n") >= 4
    assert "Service settlement" in index


# -- closing fixes after the sixth review ------------------------------------

@pytest.mark.parametrize("order", [(PROFILE, OTHER), (OTHER, PROFILE)])
@pytest.mark.parametrize("where", ["progress", "discovery"])
def test_the_old_key_stays_with_the_profile_that_owns_it_in_either_order(tmp_path, order, where):
    app = make_app(tmp_path, "--discover")
    app._list_problems = {}
    old = app_mod.Document(category="Statement", document_id=ident(1))
    rec = {**old.to_dict(), "profile_id": PROFILE, "state": "discovered"}
    (app.progress if where == "progress" else app.discovery).update(old.key, rec, save=False)
    for who in order:
        _record(app, profile_id=who)
    mine = {r["profile_id"]: k for k, r in app.discovery.data.items()}
    assert mine[PROFILE] == old.key and mine[OTHER] != old.key


@pytest.mark.parametrize("order", [(PROFILE, OTHER), (OTHER, PROFILE)])
def test_with_no_owner_the_first_takes_the_old_key_and_it_is_written_at_once(tmp_path, order):
    app = make_app(tmp_path, "--discover")
    app._list_problems = {}
    old = app_mod.Document(category="Statement", document_id=ident(1))
    app.discovery.update(old.key, {**old.to_dict(), "profile_id": "", "state": "discovered"}, save=False)
    for who in order:
        _record(app, profile_id=who)
    assert app.discovery.get(old.key)["profile_id"] == order[0]
    assert len(app.discovery.data) == 2


def test_a_filtered_list_is_not_called_whole():
    answers = [Response(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents?type=STATEMENT", [doc(1)]),
               Response(f"{BASE}/api/claim/customer/profiles/{PROFILE}/claims", [])]
    got = site.read_listing(Page(answers))
    assert got["problems"].get("pages")
    plain = lists() + [Response(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents?type=STATEMENT", [doc(1)])]
    assert len(site.read_listing(Page(plain))["profiles"][0]["documents"]) == len(DOCUMENTS)


def test_the_same_id_twice_in_one_profile_is_one_record_and_not_whole():
    answers = [listed(PROFILE, "documents", [doc(1), doc(1)], headers={"x-total-count": "2"}),
               listed(PROFILE, "claims", [])]
    report = {}
    found = site.collect_documents(Page(answers), report=report)
    assert len(found) == 1 and report["problems"].get("doubt") == 1


def test_a_whole_answer_beats_a_longer_partial_one_and_a_later_equal_one_wins():
    partial = listed(PROFILE, "documents", [doc(1), doc(2), doc(3)], headers={"x-total-count": "9"})
    whole = listed(PROFILE, "documents", [doc(1), doc(2)], headers={"x-total-count": "2"})
    got = site.read_listing(Page([partial, whole, listed(PROFILE, "claims", [])]))
    assert len(got["profiles"][0]["documents"]) == 2
    first = listed(PROFILE, "claims", [{"id": ident(100), "status": "paid"}])
    later = listed(PROFILE, "claims", [{"id": ident(100), "status": "paid", "resolution_documents": [ident(1)]}])
    got = site.read_listing(Page([listed(PROFILE, "documents", [doc(1)]), first, later]))
    assert got["profiles"][0]["claims"][0].get("resolution_documents") == [ident(1)]


def test_a_person_missing_is_judged_before_the_date_filter(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--discover", "--year", "2026")
    both = [listed(PROFILE, "documents", [doc(1)]), listed(PROFILE, "claims", []),
            listed(OTHER, "documents", [doc(2, created="2020-01-02T10:00:00+00:00")]),
            listed(OTHER, "claims", [])]
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app, "page", lambda: Page(both))
    app.args.year = None
    app.cmd_discover()                      # all dates, both people seen
    app.args.year = 2026
    app.cmd_discover()
    assert len(app.discovery.data) == 2 and "late" not in app._list_problems
    assert "left the policy for good" in app_mod.LIST_NOTES["late"]


@pytest.mark.parametrize("claim", [
    {"id": ident(101), "status": "paid", "resolution_documents": [ident(1)],
     "resolution_document_details": ["x"]},
    {"id": ident(101), "status": "paid", "resolution_documents": [ident(1)],
     "resolution_document_details": [{"a": 1}]},
])
def test_any_error_in_one_persons_data_costs_only_that_person(claim):
    answers = lists() + [listed(OTHER, "documents", [doc(21)]), listed(OTHER, "claims", [claim])]
    report = {}
    found = site.collect_documents(Page(answers), report=report)
    assert {d["profile_id"] for d in found} == {PROFILE} and report["problems"].get("other") == 1


# -- after the seventh review --------------------------------------------------

@pytest.mark.parametrize("order", [(PROFILE, OTHER), (OTHER, PROFILE)])
@pytest.mark.parametrize("blank", [False, True])
def test_the_saved_file_says_whose_the_old_key_is(tmp_path, order, blank):
    app = make_app(tmp_path, "--discover")
    app._list_problems = {}
    old = app_mod.Document(category="Statement", document_id=ident(1))
    saved = {**old.to_dict(), "profile_id": "" if blank else PROFILE, "state": "downloaded",
             "date": "2026-01-02", "kind_words": "Service settlement", "pdf_filename": "mine.pdf",
             "pdf_path": "/out/mine.pdf", "downloaded_ok": True,
             "href": site.document_url(PROFILE, ident(1))}
    app.progress.update(old.key, saved, save=False)
    app.discovery.update(old.key, {**old.to_dict(), "profile_id": OTHER, "claims": ["theirs"],
                                   "date": "2020-09-09", "kind_words": "Cancellation",
                                   "state": "discovered"}, save=False)
    for who in order:
        _record(app, profile_id=who)
        assert app.discovery.get(old.key)["profile_id"] == PROFILE
        assert "theirs" not in app.discovery.get(old.key)["claims"]
    mine = {r["profile_id"]: k for k, r in app.discovery.data.items()}
    assert mine[PROFILE] == old.key and mine[OTHER] != old.key
    assert app.progress.get(mine[OTHER]) is None
    listed_now, kept = app.discovery.get(old.key), app.progress.get(old.key)
    assert not listed_now.get("pdf_path") and not listed_now.get("pdf_filename")
    assert not listed_now.get("downloaded_ok")
    assert kept["pdf_path"] == "/out/mine.pdf" and kept["downloaded_ok"] is True
    app.write_settlement_index()
    sheet = (app.paths.root / app_mod.storage.SETTLEMENT_INDEX_NAME).read_text(encoding="utf-8-sig")
    row = next(line for line in sheet.splitlines() if "mine.pdf" in line)
    assert "2026-01-02" in row and "Service settlement" in row
    assert "2020-09-09" not in sheet and "Cancellation" not in sheet


def test_a_filtered_view_that_holds_more_than_the_list_is_a_problem():
    view = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents?type=STATEMENT"
    more = site.read_listing(Page(lists() + [Response(view, [doc(55)])]))
    assert more["problems"].get("pages")
    same = site.read_listing(Page(lists() + [Response(view, [doc(1)])]))
    assert not same["problems"].get("pages")
    said = Response(view, [doc(1)])
    said.headers = {**dict(said.headers or {}), "x-total-count": "2"}
    assert site.read_listing(Page(lists() + [said]))["problems"].get("pages")


def test_an_id_of_another_shape_never_stops_the_other_profiles():
    odd = {**doc(21), "id": {"a": 1}}
    answers = lists() + [listed(OTHER, "documents", [odd]), listed(OTHER, "claims", [])]
    found = site.collect_documents(Page(answers), report={})
    assert PROFILE in {d["profile_id"] for d in found}


def test_an_empty_retry_without_headers_never_replaces_records():
    short = listed(PROFILE, "documents", [doc(1), doc(2)], headers={"x-total-count": "3"})
    got = site.read_listing(Page([short, listed(PROFILE, "documents", []), listed(PROFILE, "claims", [])]))
    assert len(got["profiles"][0]["documents"]) == 2
    assert got["problems"].get("pages") and got["problems"].get("doubt")


# -- the conventions every app keeps -------------------------------------------

def test_why_a_list_was_not_whole_can_be_read_in_a_shared_file():
    from paperpull_core import words
    names = app_mod._for_the_file({why: 1 for why in app_mod.LIST_NOTES})
    assert len(names) == len(app_mod.LIST_NOTES)
    own = words.words_for("ottonova", site)
    assert [n for n in names if words.shape(n, own) != n] == []


@pytest.mark.parametrize("mode", ["discover", "pilot", "all"])
def test_only_a_download_run_uses_the_partial_list_before_stopping(tmp_path, monkeypatch, mode):
    from paperpull_core import listing
    from paperpull_core.run_reporting import ListNotRead

    app = make_app(tmp_path, "--" + mode)
    answers = lists()
    answers[0].headers = {"x-has-more": "true"}
    monkeypatch.setattr(app, "page", lambda: Page(answers))
    monkeypatch.setattr(app, "check_session", lambda page: None)
    processed = []
    finished = []
    finish = listing.finish_partial

    def process(docs, dry_run=False):
        assert app._listing_partial and listing.last(app) == listing.STOPPED
        processed.extend(docs)

    def finish_partial(run):
        finished.append(run)
        finish(run)

    monkeypatch.setattr(app, "process", process)
    monkeypatch.setattr(listing, "finish_partial", finish_partial)
    with pytest.raises(ListNotRead):
        if mode == "discover":
            app.cmd_discover(alone=True)
        elif mode == "pilot":
            app.cmd_pilot()
        else:
            app.cmd_run(mode)
    assert len(app.discovery.data) == 3
    assert listing.last(app) == listing.STOPPED
    assert len(processed) == (0 if mode == "discover" else 3)
    assert finished == [app]


def test_an_exception_from_a_download_leaves_only_its_kind(tmp_path, monkeypatch, caplog):
    app = make_app(tmp_path, "--all")
    doc = app_mod.Document(document_id=ident(1))
    private = "invented-invoice.pdf"

    def download(*args):
        raise TimeoutError(f"timeout for {private}")

    monkeypatch.setattr(app, "page", lambda: None)
    monkeypatch.setattr(app, "download_one", download)
    app.process([doc])
    assert app.stats["failed"] == 1
    assert "timeout" in caplog.text.lower()
    assert private not in caplog.text
    record = app.progress.get(doc.key)
    assert "timeout" in record["notes"].lower()
    assert private not in record["notes"]


def test_an_invalid_pdf_leaves_no_private_validation_details(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--all")
    doc = app_mod.Document(document_id=ident(1), category=storage.STATEMENT)
    private = "invented-invoice.pdf"

    def capture(page, profile_id, document_id, out_path):
        out_path.write_bytes(b"%PDF-invented")
        return True

    monkeypatch.setattr(site, "download_document", capture)
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app, "_number_the_file", lambda doc, path: path)
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda *a: SimpleNamespace(ok=False, reason=f"could not read {private}"))
    app.download_one(None, doc, "settlement.pdf")
    record = app.progress.get(doc.key)
    assert record["state"] == "Needs Manual Review"
    assert private not in record["notes"]
    assert private not in capsys.readouterr().out


def test_manual_review_keeps_a_file_that_took_the_chosen_name(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--all")
    doc = app_mod.Document(document_id=ident(1), category=storage.STATEMENT)
    chosen = app.paths.manual_review / "settlement.pdf"
    unique_path = app_mod.unique_path

    def capture(page, profile_id, document_id, out_path):
        out_path.write_bytes(b"%PDF-invented")
        return True

    def name(folder, *args, **kwargs):
        path = unique_path(folder, *args, **kwargs)
        if path == chosen:
            path.write_bytes(b"already there")
        return path

    monkeypatch.setattr(site, "download_document", capture)
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app, "_number_the_file", lambda doc, path: path)
    monkeypatch.setattr(app_mod, "unique_path", name)
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda *a: SimpleNamespace(ok=False, reason="PDF has no pages"))
    app.download_one(None, doc, chosen.name)
    saved = Path(app.progress.get(doc.key)["pdf_path"])
    assert chosen.read_bytes() == b"already there"
    assert saved.parent == chosen.parent and saved != chosen
    assert saved.read_bytes() == b"%PDF-invented"
