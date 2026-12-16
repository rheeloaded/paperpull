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
    assert site.read_listing(Page(answers))["profile_id"] == PROFILE


def test_documents_and_claims_for_different_profiles_are_refused():
    answers = [listed(PROFILE, "documents", DOCUMENTS), listed(OTHER, "claims", CLAIMS)]
    with pytest.raises(site.ListUnread):
        site.read_listing(Page(answers), timeout_ms=500)


def test_two_profiles_answering_one_list_are_refused():
    answers = lists() + [listed(OTHER, "documents", DOCUMENTS)]
    with pytest.raises(site.ListUnread):
        site.read_listing(Page(answers), timeout_ms=500)


@pytest.mark.parametrize("gone", ["type", "category"])
def test_a_document_that_lost_what_kind_it_is_refuses_the_list(gone):
    broken = {k: v for k, v in doc(1).items() if k != gone}
    with pytest.raises(site.ListUnread):
        site.settlements([broken, doc(2)])
    with pytest.raises(site.ListUnread):
        site.settlements([{**doc(1), gone: None}])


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
    broken = [{k: v for k, v in doc(1).items() if k != "type"}]
    monkeypatch.setattr(app, "page", lambda: Page(lists(broken)))
    monkeypatch.setattr(app, "check_session", lambda page: None)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert app.discovery.data == {}
    note = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
    assert note.get("complete") is False


# -- the key ---------------------------------------------------------------

def test_a_settlement_with_no_id_has_no_key_and_is_refused_earlier():
    with pytest.raises(ValueError):
        app_mod.Document(category="Statement", date="2026-01-02").key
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


def test_the_pilot_report_names_no_title_id_or_folder(tmp_path, capsys):
    app = make_app(tmp_path, "--pilot")
    one = app_mod.Document(category="Statement", summary="Statement 2026-001",
                           title="Leistungsabrechnung Bill", date="2026-01-02",
                           document_id=ident(1), profile_id=PROFILE, notes="Bill May")
    app.progress.update(one.key, dict(one.to_dict(), state="Failed",
                                      pdf_filename="2026_01_02-Bill May.pdf"), save=False)
    two = app_mod.Document(category="Statement", date="2026-01-03", document_id=ident(2))
    app._pilot_report([one, two])
    shown = capsys.readouterr().out
    for word in ("Bill", "May", "Leistungsabrechnung", ident(1), ident(2), str(tmp_path),
                 ".pdf", "Failed:"):
        assert word not in shown, word
    assert "0 of 2 saved" in shown and "document 1" in shown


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
