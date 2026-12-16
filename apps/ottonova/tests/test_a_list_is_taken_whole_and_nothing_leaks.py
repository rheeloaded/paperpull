"""A list is taken only when it is whole and the tab stayed on the site, the
reports keep no word of the account, and Rename follows what a download wrote.
Every id, name and amount here is invented."""
import json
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


# -- an incomplete or mixed list -------------------------------------------

@pytest.mark.parametrize("headers", [
    {"link": '<https://www.ottonova.de/api/x?page=2>; rel="next"'},
    {"Link": '<https://www.ottonova.de/api/x?page=2>; rel=next, <y>; rel="last"'},
    {"x-total-count": "9"},
    {"x-total-count": "many"},
    {"x-next-page": "2"},
    {"x-has-more": "true"},
])
@pytest.mark.parametrize("which", ["documents", "claims"])
def test_a_list_that_says_there_is_more_is_no_list(headers, which):
    answers = lists()
    answers[0 if which == "documents" else 1].headers = headers
    with pytest.raises(site.ListUnread):
        site.read_listing(Page(answers), timeout_ms=500)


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


def test_two_profiles_answering_one_list_are_refused():
    answers = lists() + [listed(OTHER, "documents", DOCUMENTS)]
    with pytest.raises(site.ListUnread):
        site.read_listing(Page(answers), timeout_ms=500)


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


def test_the_pilot_report_shows_the_persons_own_titles_and_files(tmp_path, capsys):
    """On their own screen, as every app's does."""
    app = make_app(tmp_path, "--pilot")
    one = app_mod.Document(category="Statement", summary="Statement 2026-001",
                           title="Leistungsabrechnung", date="2026-01-02",
                           document_id=ident(1), profile_id=PROFILE)
    app.progress.update(one.key, dict(one.to_dict(), state="Completed",
                                      pdf_filename="2026_01_02-Service settlement 2026-001.pdf"),
                        save=False)
    app._pilot_report([one])
    shown = capsys.readouterr().out
    assert "Leistungsabrechnung" in shown and "2026_01_02-Service settlement 2026-001.pdf" in shown


def test_the_failure_file_and_survey_are_never_made_from_a_tab_off_the_site(tmp_path, monkeypatch):
    app = make_app(tmp_path, "--diagnose")
    off = Page([])
    off.url = "https://elsewhere.example/sign-in"
    app._work_page = off
    got = {}
    monkeypatch.setattr(app_mod.failure, "write_survey", lambda *a, **k: got.update(k))
    app.write_survey()
    assert got["page"] is None and got["journal"] is None
    app._work_page = Survey()
    app.write_survey()
    assert got["page"] is not None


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
        with pytest.raises(site.ListUnread):
            site.read_listing(Page(answers), timeout_ms=500)


def test_a_query_that_asks_for_no_part_of_a_list_is_let_be():
    answers = lists() + [Response(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents?lang=de",
                                  [doc(9)])]
    assert site.read_listing(Page(answers))["profiles"][0]["profile_id"] == PROFILE


def test_a_second_answer_that_differs_makes_it_not_whole():
    answers = lists() + [lists([doc(1)])[0]]
    with pytest.raises(site.ListUnread):
        site.read_listing(Page(answers), timeout_ms=500)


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
    if whole:
        assert site.read_listing(Page(answers))["profiles"][0]["profile_id"] == PROFILE
    else:
        with pytest.raises(site.ListUnread):
            site.read_listing(Page(answers), timeout_ms=500)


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


def test_an_unknown_kind_is_named_to_the_person_and_the_list_is_not_whole(tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, "--discover")
    odd = {**doc(7, kind="invoice-reminder.pdf"), "name": "Leistungsabrechnung"}
    monkeypatch.setattr(app, "page", lambda: Page(lists(DOCUMENTS + [odd])))
    monkeypatch.setattr(app, "check_session", lambda page: None)
    app.cmd_discover()
    app._say_unknown_kinds()
    said = capsys.readouterr().out
    assert "1 document(s) of a kind this app does not know were left" in said
    assert "invoice-reminder.pdf (1)" in said
    assert len(app.discovery.data) == 3                # the known ones were taken
    note = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
    assert note.get("complete") is False
    assert app.stats["unrecognized_types"] == 1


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


def test_a_dependents_documents_with_no_claims_answer_are_not_a_list():
    late = [(4, listed(OTHER, "documents", [doc(21)]))]
    with pytest.raises(site.ListUnread) as stopped:
        site.read_listing(Page(lists(), late=late))
    assert stopped.value.kind == "profiles"


def test_a_further_page_that_comes_late_makes_the_list_not_whole():
    next_page = Response(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents?page=2",
                         [doc(9)])
    with pytest.raises(site.ListUnread) as stopped:
        site.read_listing(Page(lists(), late=[(5, next_page)]))
    assert stopped.value.kind == "pages"


def test_a_different_answer_that_comes_late_makes_the_list_not_whole():
    again = lists([doc(1)])[0]
    with pytest.raises(site.ListUnread):
        site.read_listing(Page(lists(), late=[(8, again)]))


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


def test_a_slow_page_that_gave_one_list_is_slow(monkeypatch):
    page = Page(lists()[:1])
    page.url = f"{BASE}/web-app/document"
    with pytest.raises(site.ListUnread) as stopped:
        site.read_listing(page, timeout_ms=500)
    assert stopped.value.kind == "slow"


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
    app._waiting_for_the_person(page, "x")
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
