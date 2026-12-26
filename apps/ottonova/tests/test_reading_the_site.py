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
    def __init__(self, url, payload=None, body=b"", status=200, method="GET", headers=None):
        self.url, self.status = url, status
        self._body = body if payload is None else json.dumps(payload).encode()
        self.headers = headers or {}
        self.request = Request(url, main=False, method=method)

    def body(self):
        return self._body


class Request:
    """A request the tab made. `main` is a move of the tab itself."""

    def __init__(self, url, main=True, method="GET"):
        self.url, self.method, self.main = url, method, main
        self.frame = "main" if main else "frame"

    def is_navigation_request(self):
        return True


class Page:
    """A tab that answers a navigation with the responses it was given. `hops`
    are the addresses its requests went through on the way, a redirect's
    included, and `lands` where it ended."""

    main_frame = "main"

    def __init__(self, responses, lands=None, hops=(), late=(), asks=(), failures=()):
        self.responses, self.lands, self.url = responses, lands, "about:blank"
        self.hops, self.late, self.waits = hops, list(late), 0
        self.asks, self.failures = list(asks), list(failures)
        self.watchers = {"response": [], "request": [], "requestfailed": []}
        self.went, self.routes, self.read, self.read_at = [], [], [], []

    def on(self, event, fn):
        self.watchers[event].append(fn)

    def remove_listener(self, event, fn):
        self.watchers[event].remove(fn)

    def route(self, pattern, fn):
        self.routes.append((pattern, fn))

    def is_closed(self):
        return False

    def goto(self, url, **_):
        self.went.append(url)
        for hop in self.hops:
            for fn in list(self.watchers["request"]):
                fn(Request(hop))
        self.url = self.lands or url
        for response in self.responses:
            for fn in list(self.watchers["request"]):
                fn(response.request)
            for fn in list(self.watchers["response"]):
                fn(response)

    def wait_for_timeout(self, _ms):
        """Time passes, and answers the page was still waiting for arrive."""
        self.waits += 1
        for when, request in list(self.asks):
            if when == self.waits:
                self.asks.remove((when, request))
                for fn in list(self.watchers["request"]):
                    fn(request)
        for when, request in list(self.failures):
            if when == self.waits:
                self.failures.remove((when, request))
                for fn in list(self.watchers["requestfailed"]):
                    fn(request)
        for when, response in list(self.late):
            if when == self.waits:
                self.late.remove((when, response))
                for fn in list(self.watchers["request"]):
                    fn(response.request)
                for fn in list(self.watchers["response"]):
                    fn(response)

    def locator(self, _selector):
        self.read.append(_selector)
        self.read_at.append(self.url)
        return SimpleNamespace(count=lambda: 0)

    def title(self):
        self.read.append("title")
        self.read_at.append(self.url)
        return ""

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
    assert page.went == [site.URLS["documents"]] and not any(page.watchers.values())


def test_a_page_sent_elsewhere_is_a_session_that_ended():
    with pytest.raises(site.SessionExpired):
        site.read_listing(Page([], lands=BASE + "/anywhere"), timeout_ms=500)


def test_half_a_list_is_no_list():
    with pytest.raises(site.ListUnread):
        site.read_listing(Page(lists()[:1]), timeout_ms=500)


def test_the_download_takes_only_that_documents_pdf(tmp_path):
    from paperpull_core.testkit import text_pdf

    other = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(2)}/aggregate-pdf"
    mine = other.replace(ident(2), ident(1))
    pdf = text_pdf(["my settlement"])
    page = Page([Response(other, body=text_pdf(["another settlement"])), Response(mine, body=pdf)])
    out = tmp_path / "a.pdf"
    assert site.download_document(page, PROFILE, ident(1), out)
    assert out.read_bytes() == pdf


def test_an_answer_that_is_no_pdf_saves_nothing(tmp_path):
    url = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(1)}/aggregate-pdf"
    page = Page([Response(url, body=b"<html>")])
    assert not site.download_document(page, PROFILE, ident(1), tmp_path / "a.pdf")
    assert not list(tmp_path.iterdir())


def test_a_file_that_took_the_download_name_is_not_counted_as_saved(tmp_path):
    from paperpull_core.testkit import sample_pdf

    url = f"{BASE}/api/customer/customer/profiles/{PROFILE}/documents/{ident(1)}/aggregate-pdf"
    page = Page([Response(url, body=sample_pdf())])
    out = tmp_path / "a.pdf"
    out.write_bytes(b"already there")
    assert not site.download_document(page, PROFILE, ident(1), out)
    assert out.read_bytes() == b"already there"


def routed(method, path, url=None, main=False, status=200):
    """The route actions for one request."""
    done = []
    page = Page([])
    request = Request(url or BASE + path, main=main, method=method)
    answer = SimpleNamespace(status=status, dispose=lambda: None)

    def fetch(*, max_redirects):
        assert max_redirects == 0
        done.append("fetch")
        return answer

    def fulfill(*, response):
        assert response is answer
        done.append("fulfill")

    route = SimpleNamespace(request=request, abort=lambda *a: done.append("abort"),
                            fallback=lambda: done.append("go"), fetch=fetch, fulfill=fulfill)
    site.block_writes(page)
    pattern, handle = page.routes[0]
    assert pattern == "**/*"
    handle(route)
    return done


@pytest.mark.parametrize("method,path,blocked", [
    ("GET", f"/api/customer/customer/profiles/{PROFILE}/documents", False),
    ("OPTIONS", f"/api/customer/customer/profiles/{PROFILE}/documents", False),
    ("PUT", f"/api/customer/customer/profiles/{PROFILE}/documents/x/read", True),
    ("PATCH", f"/api/customer/documents/{ident(1)}/read", True),
    ("PATCH", "/api/customer/documents/read-all", True),
    ("POST", f"/api/customer/customer/profiles/{PROFILE}/feedbacks", True),
    ("POST", f"/api/claim/customer/profiles/{PROFILE}/claims", True),
    ("DELETE", f"/api/customer/customer/profiles/{PROFILE}/documents/x", True),
    ("POST", "/api/customer/anything/new", True),
    ("POST", "/web-app/document", True),
    ("POST", "/api/auth/token/refresh/other", True),
])
def test_the_pages_writes_to_ottonova_are_cut_off(method, path, blocked):
    assert routed(method, path) == ["abort" if blocked else "go"]


def test_a_write_to_the_apps_other_host_is_cut_off_too():
    assert routed("PATCH", "", url="https://app.ottonova.de/api/customer/documents/x/read") == ["abort"]


@pytest.mark.parametrize("path", ["/api/auth/token/refresh", "/api/auth/token/refresh/"])
def test_a_renewal_is_sent_once_and_its_answer_is_given_back(path):
    assert routed("POST", path) == ["fetch", "fulfill"]


@pytest.mark.parametrize("status", [307, 308])
def test_a_renewal_redirect_is_never_followed_or_given_to_the_browser(status):
    assert routed("POST", "/api/auth/token/refresh", status=status) == ["fetch", "abort"]


def test_a_write_to_another_site_is_cut_off_even_at_the_renewal_path():
    assert routed("POST", "", url="https://elsewhere.example/api/auth/token/refresh") == ["abort"]


def test_the_cut_off_is_in_place_before_the_first_page_is_opened(tmp_path, monkeypatch):
    """The tab is guarded, and only then sent to the site."""
    order = []
    page = Page([])
    page.route = lambda *a: order.append("route")
    page.goto = lambda *a, **k: order.append("goto")
    # The core's guard opens the page through the browser's own session,
    # which this stand-in page has none of. It stands in for that here.
    monkeypatch.setattr(site.redirects, "open_sign_in",
                        lambda pg, url, guard: pg.goto(url) or True)
    config = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    config.update({"owner": "Dana Example", "output_dir": str(tmp_path / "out")})
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(config), encoding="utf-8")
    app = app_mod.App(app_mod.build_parser().parse_args(["--config", str(cfg), "--login"]))
    app._context = SimpleNamespace(pages=[], new_page=lambda: page)
    app._cdp_mode = False
    monkeypatch.setattr(app_mod.App, "requests", property(lambda self: None))
    app.page()
    assert order == ["route", "goto"]


@pytest.mark.parametrize("url", [
    "https://elsewhere.example/sign-in",
    "https://www.ottonova.de.example/web-app",
])
def test_a_move_of_the_tab_to_another_site_is_never_asked(url):
    assert routed("GET", "", url=url, main=True) == ["abort"]


def test_another_sites_requests_the_page_itself_makes_are_left_alone():
    assert routed("GET", "", url="https://fonts.example/a.woff") == ["go"]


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
    ("https://app.ottonova.de/web-app/document", True),
    ("https://other.www.ottonova.de/web-app/document", False),
    ("https://www.www.ottonova.de/web-app/document", False),
    ("https://x.app.ottonova.de/web-app/document", False),
    ("https://ottonova.de/web-app/document", False),
    ("https://evilwww.ottonova.de/web-app/document", False),
    ("https://www.ottonova.de.evil.test/web-app/document", False),
    ("https://notottonova.de/web-app/document", False),
])
def test_only_ottonovas_hosts(url, ok):
    assert site.is_safe_url(url) is ok


def test_the_template_starts_an_install_on_its_own_port():
    template = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
    others = [json.loads(p.read_text(encoding="utf-8")).get("cdp_url")
              for p in APP.parent.glob("*/config.example.json") if p.parent != APP]
    assert template["cdp_url"] not in others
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
