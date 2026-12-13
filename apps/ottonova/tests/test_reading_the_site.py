"""The list, the invoice links, the download and the read-only block, against
stand-ins. No browser is started and every id, date, number and amount here is
invented."""
import json
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import ottonova_docs as app_mod
import ottonova_site as site

APP = Path(__file__).resolve().parents[1]
PROFILE = "00000000-0000-0000-0000-0000000000aa"
BASE = "https://www.ottonova.de"


def ident(n):
    return f"00000000-0000-0000-0000-{n:012d}"


def doc(n, kind="STATEMENT", category="from_insurance", created="2026-01-02T10:00:00+00:00"):
    return {"id": ident(n), "name": "Leistungsabrechnung", "type": kind,
            "category": category, "created": created}


DOCUMENTS = [
    doc(1),
    doc(2, "statement-adjustment.pdf", created="2026-02-03T10:00:00+00:00"),
    doc(3, "statement-cancellation.pdf", created="2026-03-04T10:00:00+00:00"),
    doc(4, "endorsement.pdf"),
    doc(5, "promise.pdf"),
    doc(6, "leistung-rechnungen-arzt-ambulant", category="from_customer"),
]

CLAIMS = [{"id": ident(100), "status": "paid", "initiating_document_id": ident(6),
           "resolution_documents": [ident(1)],
           "resolution_document_details": {"invoice_amount": 10, "refund_amount": 8,
                                           "disbursement_amount": 8}}]


def test_only_the_three_settlement_kinds_are_taken():
    found = site.settlements(DOCUMENTS)
    assert [d["document_id"] for d in found] == [ident(1), ident(2), ident(3)]
    assert [d["kind_words"] for d in found] == [
        "Service settlement", "Service settlement correction",
        "Service settlement cancellation"]


@pytest.mark.parametrize("created,day", [
    ("2026-01-01T23:30:00+00:00", "2026-01-02"),
    ("2026-01-01T22:30:00+00:00", "2026-01-01"),
    ("2026-07-01T22:30:00+00:00", "2026-07-02"),
    ("2026-03-29T22:30:00+00:00", "2026-03-30"),
    ("2026-10-25T22:30:00+00:00", "2026-10-25"),
])
def test_the_day_is_the_german_one(created, day):
    assert site.settlements([doc(1, created=created)])[0]["date"] == day


@pytest.mark.parametrize("bad", [{"created": ""}, {"id": "../x"}])
def test_a_settlement_the_app_cannot_read_refuses_the_whole_list(bad):
    with pytest.raises(site.ListUnread):
        site.settlements([{**doc(1), **bad}])


def test_a_claim_names_the_invoice_behind_a_settlement():
    link = site.claim_links(CLAIMS, DOCUMENTS)[ident(1)][0]
    assert link["invoice_document_id"] == ident(6)
    assert link["disbursement_amount"] == 8


class Response:
    def __init__(self, url, payload=None, body=b"", status=200, method="GET"):
        self.url, self.status = url, status
        self._body = body if payload is None else json.dumps(payload).encode()
        self.headers = {}
        self.request = SimpleNamespace(method=method)

    def body(self):
        return self._body


class Page:
    """A tab that answers a navigation with the responses it was given."""

    def __init__(self, responses, lands=None):
        self.responses, self.lands, self.url = responses, lands, "about:blank"
        self.watchers, self.went = [], []

    def on(self, _event, fn):
        self.watchers.append(fn)

    def remove_listener(self, _event, fn):
        self.watchers.remove(fn)

    def goto(self, url, **_):
        self.went.append(url)
        self.url = self.lands or url
        for response in self.responses:
            for fn in list(self.watchers):
                fn(response)

    def wait_for_timeout(self, _ms):
        pass

    def locator(self, _selector):
        return SimpleNamespace(count=lambda: 0)

    @contextmanager
    def expect_response(self, wanted, timeout=None):
        answer = SimpleNamespace(value=None)
        yield answer
        hits = [r for r in self.responses if wanted(r)]
        if not hits:
            raise TimeoutError()
        answer.value = hits[0]


def lists(documents=DOCUMENTS, claims=CLAIMS):
    return [Response(f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents", documents),
            Response(f"{BASE}/api/claim/customer/profiles/{PROFILE}/claims", claims)]


def test_the_list_is_read_from_what_the_page_was_answered():
    page = Page(lists())
    found = site.collect_documents(page)
    assert [d["date"] for d in found] == ["2026-03-04", "2026-02-03", "2026-01-02"]
    assert found[-1]["claims"][0]["claim_id"] == ident(100)
    assert page.went == [site.URLS["documents"]] and not page.watchers


def test_a_page_sent_elsewhere_is_a_session_that_ended():
    with pytest.raises(site.SessionExpired):
        site.read_listing(Page([], lands=BASE + "/anywhere"), timeout_ms=500)


def test_half_a_list_is_no_list():
    with pytest.raises(site.ListUnread):
        site.read_listing(Page(lists()[:1]), timeout_ms=500)


def test_the_download_takes_only_that_documents_pdf(tmp_path):
    other = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(2)}/aggregate-pdf"
    mine = other.replace(ident(2), ident(1))
    page = Page([Response(other, body=b"%PDF-other"), Response(mine, body=b"%PDF-mine")])
    out = tmp_path / "a.pdf"
    assert site.download_document(page, PROFILE, ident(1), out)
    assert out.read_bytes() == b"%PDF-mine"


def test_an_answer_that_is_no_pdf_saves_nothing(tmp_path):
    url = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(1)}/aggregate-pdf"
    page = Page([Response(url, body=b"<html>")])
    assert not site.download_document(page, PROFILE, ident(1), tmp_path / "a.pdf")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("method,path,blocked", [
    ("GET", f"/api/customer/customer/profiles/{PROFILE}/documents", False),
    ("PUT", f"/api/customer/customer/profiles/{PROFILE}/documents/x/read", True),
    ("POST", f"/api/customer/customer/profiles/{PROFILE}/feedbacks", True),
    ("POST", f"/api/claim/customer/profiles/{PROFILE}/claims", True),
    ("DELETE", f"/api/customer/customer/profiles/{PROFILE}/documents/x", True),
    ("POST", "/api/auth/token/refresh", False),
])
def test_the_pages_writes_under_a_profile_are_cut_off(method, path, blocked):
    done = []
    route = SimpleNamespace(request=SimpleNamespace(method=method, url=BASE + path),
                            abort=lambda: done.append("abort"),
                            continue_=lambda: done.append("go"))
    site._refuse_writes(route)
    assert done == ["abort" if blocked else "go"]


@pytest.mark.parametrize("text,number", [
    ("Leistungsabrechnung 2026/001\nRechnung Nr. 1234567/20260101", "2026-001"),
    ("Korrektur zur Leistungsabrechnung 2025/12", "2025-12"),
    ("Stornierung der Leistungsabrechnung Nr. 2026/003", "2026-003"),
    ("Rechnung Nr. 1234567/20260101 vom 01.01.2026", ""),
])
def test_the_number_is_read_from_the_heading(text, number):
    assert app_mod.settlement_number(text) == number


def test_two_settlements_of_one_day_stay_two():
    one = app_mod.Document(category="Statement", date="2026-01-02", document_id=ident(1))
    two = app_mod.Document(category="Statement", date="2026-01-02", document_id=ident(2))
    assert one.key != two.key


@pytest.mark.parametrize("name", ["Feedback senden", "Upload", "Rechnung einreichen", "Senden",
                                  "Einstellungen", "Kündigen"])
def test_nothing_that_sends_or_changes_is_a_safe_control(name):
    assert not site.is_safe_control(name)


@pytest.mark.parametrize("url,ok", [
    ("https://www.ottonova.de/web-app/document", True),
    ("http://www.ottonova.de/web-app/document", False),
    ("https://www.ottonova.de.example/", False),
    ("https://evil.test/www.ottonova.de", False),
])
def test_only_ottonovas_hosts(url, ok):
    assert site.is_safe_url(url) is ok


def test_the_template_starts_an_install_on_its_own_port():
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    assert template["cdp_url"] == "http://127.0.0.1:9343"
    assert template["document_types"] == storage.ALL_CATEGORIES


def test_amounts_are_cents():
    assert app_mod.euros(1234) == "12.34"
    assert app_mod.euros(None) == "" and app_mod.euros("12") == ""


def test_a_run_saves_a_settlement_under_its_number(tmp_path, monkeypatch, capsys):
    from paperpull_core.testkit import StrictDelivery
    spy = StrictDelivery().install(monkeypatch)
    cfg = tmp_path / "config.json"
    config = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    config.update({"owner": "Dana Example", "output_dir": str(tmp_path / "out"),
                   "delay_min_seconds": 0, "delay_max_seconds": 0})
    cfg.write_text(json.dumps(config), encoding="utf-8")
    app = app_mod.App(app_mod.build_parser().parse_args(["--config", str(cfg), "--all"]))
    pdf = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(1)}/aggregate-pdf"
    page = Page([Response(pdf, body=b"%PDF-mine")])
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(app_mod.pdf_reader, "page_texts",
                        lambda *a, **k: ["Leistungsabrechnung 2026/001"])
    monkeypatch.setattr(app_mod.receipt_pdf, "validate_pdf",
                        lambda *a: SimpleNamespace(ok=True, size_bytes=9, page_count=1))
    one = app_mod.Document(category="Statement", summary="Statement",
                           kind_words="Service settlement",
                           date="2026-01-02", document_id=ident(1), profile_id=PROFILE)
    app.discovery.update(one.key, one.to_dict(), save=False)
    app.process([one])
    assert spy.calls and spy.calls[0].name == "place"
    saved = app.progress.get(one.key)
    assert saved["pdf_filename"] == "2026_01_02-Service settlement 2026-001.pdf"
    assert app.discovery.get(one.key)["summary"] == "2026-001"
    assert "Every file is already named" in _renaming(app, capsys)


def _renaming(app, capsys):
    capsys.readouterr()
    app.progress.save()
    app.discovery.save()
    app.cmd_rename()
    return capsys.readouterr().out
