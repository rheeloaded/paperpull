"""A personal account with no monthly list keeps its statements on the
reports page, made on request (#284).

Every body here is invented, in the shape of the keys a recording showed
(reports, hasMore, id, createdOn, duration, fileFormat, type, reportStatus)
and nothing else of it. Nothing is asked of PayPal. The page is a fake whose
answers come from a script, and the reports page is stood in for by a
stub, so these hold the choice between the two lists, the counts and the
words the run says.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import paypal_docs
import paypal_site as site

APP_DIR = Path(__file__).resolve().parents[1]

READY = {"id": "r1", "createdOn": "2031-09-02T08:00:00Z", "duration": "2031-08-01 to 2031-08-31",
         "fileFormat": "PDF", "type": "Statement", "action": "Download", "reportStatus": "Ready"}
PENDING = dict(READY, id="r2", duration="2031-07-01 to 2031-07-31", reportStatus="Processing")
CSV = dict(READY, id="r3", duration="2031-06-01 to 2031-06-30", fileFormat="CSV")

MONTHLY = {"data": {"statements": [
    {"year": "2031", "details": [{"date": "20310201"}]}]}}


def _view(*rows, more=False):
    view = site.Reports(None)
    view.take([(200, [{"reports": list(rows), "hasMore": more}])])
    return view


class _Page:
    url = "https://www.paypal.com/myaccount/statements/monthly"

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def goto(self, url, **_):
        pass

    def wait_for_timeout(self, _ms):
        pass

    def locator(self, *_):
        class _L:
            def count(self): return 0
        return _L()

    def evaluate(self, _js, url):
        self.calls.append(url)
        return self.answer


def _answer(status=200, body=None):
    return {"status": status, "ct": "application/json", "url": site.LIST_API, "json": body}


@pytest.fixture()
def reports(monkeypatch):
    """The reports page, standing in. `read` is what it reads as, or an
    exception to raise, and `asked` counts how often it was opened."""
    box = type("Box", (), {"read": site.listing_of(_view(READY)), "asked": 0})()

    def read(page, landed=""):
        box.asked += 1
        if isinstance(box.read, Exception):
            raise box.read
        return box.read
    monkeypatch.setattr(site, "business_statements", read)
    return box


# -- the reports list ---------------------------------------------------------

def test_a_ready_report_is_taken_and_a_pending_one_is_counted_not_failed():
    listing = site.listing_of(_view(READY, PENDING, CSV))
    assert [d.title for d in listing] == ["Monthly Statement - August 2031"]
    assert listing.counts[site.READY] == 1 and listing.counts[site.NOT_READY] == 1
    assert listing.counts[site.OTHER_TYPE] == 1
    assert listing.unread == [], "a pending report is not a failure"


def test_an_empty_reports_list_holds_nothing_and_is_not_a_failure():
    listing = site.listing_of(_view())
    assert list(listing) == [] and listing.unread == [] and listing.whole


@pytest.mark.parametrize("body", [{"reports": "none"}, {"reports": [1]}, {"nothing": []}, "x", None])
def test_a_list_in_another_shape_is_not_read_as_a_list(body):
    assert site.reports_in(body) is None
    view = site.Reports(None)
    view.take([(200, body)])
    assert not view.listed and view.unread == 1


# -- the choice between the monthly list and the reports page -----------------

def test_a_monthly_list_that_holds_months_is_used_and_the_reports_page_never_opened(reports):
    page = _Page(_answer(body=MONTHLY))
    docs = site.collect_download_docs(page)
    assert [d.title for d in docs] == ["Monthly Statement - February 2031"]
    assert not isinstance(docs, site.Listing) and reports.asked == 0


@pytest.mark.parametrize("answer", [
    _answer(body={"data": []}),            # the list is there and holds nothing
    _answer(body={"data": {"statements": []}}),
    _answer(404),                          # there is no such list
    _answer(200, {"sys": {}}),             # an answer with no statements field
])
def test_an_absent_or_empty_monthly_list_falls_back_to_the_reports_page(reports, answer):
    docs = site.collect_download_docs(_Page(answer))
    assert isinstance(docs, site.Listing) and docs.on_request
    assert [d.title for d in docs] == ["Monthly Statement - August 2031"]
    assert reports.asked == 1


def test_a_list_that_failed_is_not_taken_for_an_absent_one(reports):
    with pytest.raises(site.ListRefused):
        site.collect_download_docs(_Page(_answer(503)))
    assert reports.asked == 0


@pytest.mark.parametrize("err", [site.ReportsUnread("/reports/accountStatements"),
                                 site.SentElsewhere("/smarthelp/home")])
def test_an_empty_monthly_list_with_an_unread_reports_page_stops_and_is_never_empty(reports, err):
    reports.read = err
    with pytest.raises(type(err)):
        site.collect_download_docs(_Page(_answer(body={"data": []})))


def test_an_absent_monthly_list_with_no_readable_reports_page_stops_too(reports):
    reports.read = site.ReportsUnread("/reports/accountStatements")
    with pytest.raises(site.ReportsUnread):
        site.collect_download_docs(_Page(_answer(404)))


def test_an_error_answer_with_a_json_body_is_a_refusal_never_an_absent_list(reports):
    with pytest.raises(site.ListRefused) as got:
        site.collect_download_docs(_Page(_answer(503, {"error": "unavailable"})))
    assert not isinstance(got.value, site.ListAbsent) and reports.asked == 0


def test_a_sign_in_found_on_the_reports_page_still_stops_the_run(monkeypatch):
    def read(page, landed=""):
        monkeypatch.setattr(site, "looks_signed_out", lambda page: True)
        raise site.SessionExpired("PayPal showed a sign-in page")
    monkeypatch.setattr(site, "business_statements", read)
    with pytest.raises(site.SessionExpired):
        site.collect_download_docs(_Page(_answer(body={"data": []})))


def test_a_good_answer_with_no_statements_field_is_absent_and_falls_back(reports):
    docs = site.collect_download_docs(_Page(_answer(200, {"sys": {}})))
    assert docs.on_request and reports.asked == 1


class _El:
    def __init__(self, shows="Next", aria=None, title=None, named=None):
        self.shows, self.aria, self.title = shows, aria, title
        self.named = named if named is not None else [n for n in (aria, title) if n]
        self.clicked = 0

    def is_visible(self): return True
    def is_enabled(self): return True
    def inner_text(self, timeout=None): return self.shows
    def get_attribute(self, name):
        return {"aria-label": self.aria, "title": self.title}.get(name)
    def evaluate(self, _js): return {"shows": self.shows, "named": self.named}
    def click(self): self.clicked += 1


class _Footer:
    def __init__(self, *els):
        self.els = els

    def locator(self, _sel):
        return self

    def count(self): return len(self.els)
    def nth(self, i): return self.els[i]
    def wait_for_timeout(self, _ms): pass


def test_the_next_page_press_is_made_on_a_control_every_name_of_which_says_next():
    el = _El("Next", aria="Next page")
    assert site.next_reports_page(_Footer(el)) and el.clicked == 1


@pytest.mark.parametrize("el", [
    _El("Next", aria="Submit request"),            # shows one thing, is named another
    _El("Next", aria="Next", title="Request report"),
    _El("Next", aria="Next", named=["Create report"]),
    _El("", aria=None),                             # names nothing
])
def test_a_control_that_shows_next_but_is_named_otherwise_is_never_pressed(el):
    assert not site.next_reports_page(_Footer(el)) and el.clicked == 0


def test_a_forbidden_word_in_any_name_refuses_the_press():
    assert site.is_next_page_control(["Next"], {"shows": "Next", "named": ["Next"]})
    assert not site.is_next_page_control(["Next"], None)
    assert not site.is_next_page_control(["Next", "Request"], {"shows": "Next", "named": []})


def test_the_next_page_control_is_read_only_beside_one_that_would_make_a_report():
    bad, good = _El("Next", aria="Submit request"), _El("Next page")
    assert site.next_reports_page(_Footer(bad, good))
    assert bad.clicked == 0 and good.clicked == 1


def test_a_refused_reports_row_leaves_only_this_apps_own_words_in_the_failure_facts():
    row = dict(READY, reportStatus="Zorvexquill Holder", fileFormat="Quillzorvex")
    facts = site.row_facts(row, site.UNREAD_STATUS)
    assert facts == {"reads_as": "unread status", "status": "unknown status",
                     "type": "other", "period": "named"}
    assert "zorvex" not in json.dumps(facts).lower()


# -- what the run says --------------------------------------------------------

def _app(tmp_path, monkeypatch, found):
    cfg = json.loads((APP_DIR / "config.example.json").read_text(encoding="utf-8"))
    cfg.update({"owner": "Tester", "output_dir": str(tmp_path / "out"),
                "delay_min_seconds": 0, "delay_max_seconds": 0})
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(paypal_docs.App, "page", lambda self: object())
    monkeypatch.setattr(paypal_docs.App, "_read_statements", lambda self, page: found)
    return paypal_docs.App(paypal_docs.build_parser().parse_args(["--config", str(path)]))


def _discover(tmp_path, monkeypatch, capsys, found):
    app = _app(tmp_path, monkeypatch, found)
    app.cmd_discover()
    return app, " ".join(capsys.readouterr().out.split())


def test_when_none_are_ready_discover_says_they_are_made_on_request_and_fails_nothing(
        tmp_path, monkeypatch, capsys):
    found = site.listing_of(_view(PENDING))
    found.on_request = True
    app, said = _discover(tmp_path, monkeypatch, capsys, found)
    assert "makes these statements on request" in said and "request it on that page" in said
    assert "0 ready PDF" in said and "1 not ready yet" in said
    assert app.stats["failed"] == 0
    assert not list((tmp_path / "out").rglob("failure*"))


def test_an_empty_reports_page_says_the_same_and_is_nothing_found(tmp_path, monkeypatch, capsys):
    found = site.listing_of(_view())
    found.on_request = True
    app, said = _discover(tmp_path, monkeypatch, capsys, found)
    assert "on request" in said and "not a failure" in said
    assert app.stats["failed"] == 0 and app.discovery.data == {}


def test_ready_ones_are_recorded_under_the_same_name_a_monthly_one_has(
        tmp_path, monkeypatch, capsys):
    found = site.listing_of(_view(READY))
    found.on_request = True
    app, said = _discover(tmp_path, monkeypatch, capsys, found)
    assert "1 ready PDF" in said
    [rec] = app.discovery.data.values()
    assert rec["title"] == "Monthly Statement - August 2031" and rec["date"] == "2031-08-31"
    assert site.business_ref(rec["href"]) is not None


def test_a_business_listing_does_not_get_the_on_request_words(tmp_path, monkeypatch, capsys):
    _, said = _discover(tmp_path, monkeypatch, capsys, site.listing_of(_view(READY)))
    assert "on request" not in said and "business statements" in said


# -- the file a ready report's Download hands over ----------------------------

class _Tab:
    """A tab whose in-page answers are scripted. `link` is the one address
    the page saved a file through."""
    url = "https://www.paypal.com/reports/accountStatements"

    def __init__(self, link, answer):
        self.link, self.answer = link, answer
        self.asked = []

    def evaluate(self, js, *args):
        if "__paperpullNames" in js and "map" in js:
            return [self.link]
        self.asked.append(js)
        return self.answer


def _blob(monkeypatch, data):
    monkeypatch.setattr(site.blob_capture, "saved_links", lambda page: ["blob:https://www.paypal.com/x"])
    monkeypatch.setattr(site.blob_capture, "take",
                        lambda page, urls=None, opened=False: (data, "") if data else None)


def test_a_pdf_the_page_built_is_taken(monkeypatch, tmp_path):
    _blob(monkeypatch, b"%PDF-1.4 invented")
    assert site.taken_from_the_page(object(), tmp_path / "s.pdf") == b"%PDF-1.4 invented"


def test_a_blob_that_is_not_a_pdf_is_not_taken(monkeypatch, tmp_path):
    """The core refuses a blob that does not start as a PDF, and one over
    its size limit is refused the same way, both as nothing."""
    _blob(monkeypatch, None)
    assert site.taken_from_the_page(object(), tmp_path / "s.pdf") is None


def test_an_address_asked_again_that_is_not_a_pdf_is_not_kept(monkeypatch, tmp_path):
    out = tmp_path / "s.pdf"
    href = "https://www.paypal.com/reports/apis/rux/reports/download/x"
    monkeypatch.setattr(site.blob_capture, "saved_links", lambda page: [href])

    def asked(page, answers, held, is_safe):
        Path(held).write_bytes(b"<html>not a statement</html>")
        return True
    monkeypatch.setattr(site.capture, "ask_again", asked)
    assert site.taken_from_the_page(object(), out) is None
    assert not list(tmp_path.glob("*.asking"))


def test_an_answer_over_the_limit_is_refused_by_the_core_and_gives_nothing(monkeypatch, tmp_path):
    from paperpull_core import intake
    href = "https://www.paypal.com/reports/apis/rux/reports/download/x"
    monkeypatch.setattr(site.blob_capture, "saved_links", lambda page: [href])

    def too_big(page, js, arg=None, limit=None):
        raise intake.TooLarge("over the limit")
    monkeypatch.setattr(site.intake, "evaluate", too_big)
    page = _Tab(href, None)
    assert site.taken_from_the_page(page, tmp_path / "s.pdf") is None
    assert not (tmp_path / "s.pdf").exists()


def test_an_address_off_the_reports_path_is_never_asked_for(monkeypatch, tmp_path):
    monkeypatch.setattr(site.blob_capture, "saved_links",
                        lambda page: ["https://www.paypal.com/myaccount/transfer/send"])
    monkeypatch.setattr(site.capture, "ask_again",
                        lambda *a, **k: pytest.fail("asked an address off /reports/"))
    assert site.taken_from_the_page(object(), tmp_path / "s.pdf") is None


def test_a_reports_listing_read_in_part_records_and_downloads_nothing(tmp_path, monkeypatch, capsys):
    found = site.listing_of(_view(READY, more=True))
    found.on_request = True
    app = _app(tmp_path, monkeypatch, found)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert app.discovery.data == {}
    assert "could not page" in " ".join(capsys.readouterr().out.split())


def test_a_listing_read_in_part_is_never_recorded_on_the_business_path_either(
        tmp_path, monkeypatch):
    found = site.listing_of(_view(READY, more=True))
    app = _app(tmp_path, monkeypatch, found)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert app.discovery.data == {}


def test_diagnose_keeps_this_apps_own_categories_for_a_report_and_none_of_the_pages_words():
    row = dict(READY, reportStatus="Zorvexquill Holder", fileFormat="PDF",
               type="Zorvexquill", action="Holder Zorvex")
    got = site._row_survey(row)
    assert (got["status"], got["type"], got["kind"], got["action"]) == \
        ("unknown status", "pdf", "named", "named")
    assert "zorvex" not in json.dumps(got).lower() and "holder" not in json.dumps(got).lower()
    assert site._row_survey(READY)["status"] == "ready"
    assert site._row_survey(dict(READY, reportStatus="Pending"))["status"] == "not ready"
    assert site._row_survey({})["kind"] == "none"
