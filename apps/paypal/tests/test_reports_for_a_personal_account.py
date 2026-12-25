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
from types import SimpleNamespace

import pytest
from paperpull_core.testkit import text_pdf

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


def _view(*rows, more=False, page=None):
    view = site.Reports(page)
    if page is not None:
        view.load = page.load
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

    def read(page, landed="", page_forward=True):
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
    {"status": 403, "ct": "text/html", "url": site.LIST_API},   # no such list here (HTML)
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
    def read(page, landed="", page_forward=True):
        monkeypatch.setattr(site, "looks_signed_out", lambda page: True)
        raise site.SessionExpired("PayPal showed a sign-in page")
    monkeypatch.setattr(site, "business_statements", read)
    with pytest.raises(site.SessionExpired):
        site.collect_download_docs(_Page(_answer(body={"data": []})))


def test_a_good_answer_with_no_statements_field_is_refused_never_absent(reports):
    with pytest.raises(site.ListRefused) as got:
        site.collect_download_docs(_Page(_answer(200, {"sys": {}})))
    assert not isinstance(got.value, site.ListAbsent) and reports.asked == 0


def _html(status, url=None):
    return {"status": status, "ct": "text/html", "url": url or site.LIST_API}


def test_a_403_html_answer_on_a_signed_in_page_is_an_absent_list(reports):
    docs = site.collect_download_docs(_Page(_html(403)))
    assert docs.on_request and reports.asked == 1


@pytest.mark.parametrize("answer", [
    {"status": 403, "ct": "text/plain", "url": site.LIST_API},
    {"status": 403, "ct": "", "url": site.LIST_API},
    {"status": 403, "ct": "application/xml", "url": site.LIST_API},
    _html(401),
    _html(403, "https://www.paypal.com/signin?returnUri=x"),
    {"status": 403, "ct": "application/json", "url": site.LIST_API, "json": {"error": "no"}},
])
def test_a_401_or_a_403_that_is_a_sign_in_or_json_stays_a_sign_out(reports, answer):
    with pytest.raises(site.SessionExpired) as got:
        site.collect_download_docs(_Page(answer))
    assert not isinstance(got.value, site.ListAbsent) and reports.asked == 0


def test_a_403_on_a_page_that_looks_signed_out_stays_a_sign_out(reports, monkeypatch):
    page = _Page(_html(403))
    calls = {"n": 0}

    def signed_out(p):
        calls["n"] += 1
        return calls["n"] > 1          # the tab is signed in until the answer comes
    monkeypatch.setattr(site, "looks_signed_out", signed_out)
    with pytest.raises(site.SessionExpired):
        site.list_statements(page)


class _El:
    def __init__(self, shows="Next", aria=None, title=None, named=None, **press):
        self.shows, self.aria, self.title = shows, aria, title
        self.press = dict({"tag": "button", "type": "button", "inForm": False,
                           "formAttr": False, "href": None, "ping": False,
                           "outer_href": None, "outer_ping": False}, **press)
        self.named = named if named is not None else [n for n in (aria, title) if n]
        self.clicked = 0

    def is_visible(self): return True
    def is_enabled(self): return True
    def inner_text(self, timeout=None): return self.shows
    def get_attribute(self, name):
        return {"aria-label": self.aria, "title": self.title}.get(name)
    def evaluate(self, js):
        if "closest" in js:
            p = self.press
            return {"tag": p["tag"], "type": p["type"], "inForm": p["inForm"],
                    "formAttr": p["formAttr"],
                    "enclosing": p.get("enclosing"),
                    "own": ({"href": p["href"], "ping": p["ping"]} if p["tag"] == "a" else None),
                    "outer": ({"href": p["outer_href"], "ping": p["outer_ping"]}
                              if p["outer_href"] or p["outer_ping"] else None)}
        return {"shows": self.shows, "named": self.named}
    def click(self): self.clicked += 1


class _Footer:
    url = "https://www.paypal.com/reports/accountStatements"

    def __init__(self, *els):
        self.els = els
        self.load = 1

    def evaluate(self, js):
        assert js == "performance.timeOrigin"
        return self.load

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


@pytest.mark.parametrize("press", [
    {"tag": "button", "type": None, "inForm": True},       # a form's default button submits
    {"tag": "button", "type": "submit", "inForm": True},
    {"tag": "input", "type": "submit"},
    {"tag": "input", "type": "image"},
    {"tag": "button", "type": "button", "formAttr": True},  # names a form of its own
    {"tag": "a", "type": None, "href": "https://evil.test/reports/next"},
    {"tag": "a", "type": None, "href": "https://outside.example/next"},   # ///outside.example/next
    {"tag": "a", "type": None, "href": "https://outside.example/"},       # \\\\outside.example
    {"tag": "button", "type": "invalid", "inForm": True},
    {"tag": "button", "type": "reset", "inForm": True},
    {"tag": "button", "type": "", "inForm": True},
    {"tag": "button", "type": " button ", "inForm": True},
    {"tag": "button", "type": "BUTTON ", "inForm": True},
    {"tag": "a", "type": None, "href": "https://www.paypal.com/reports/next", "ping": True},
    {"tag": "span", "type": None, "outer_href": "https://outside.example/"},   # inside an off-site link
    {"tag": "span", "type": None,                                           # inside a submit button
     "enclosing": {"tag": "button", "type": "submit", "inForm": True, "formAttr": False}},
    {"tag": "span", "type": None,
     "enclosing": {"tag": "button", "type": None, "inForm": True, "formAttr": False}},
    {"tag": "span", "type": None,
     "enclosing": {"tag": "button", "type": "button", "inForm": False, "formAttr": True}},
    {"tag": "span", "type": None, "outer_href": "https://www.paypal.com/x", "outer_ping": True},
    {"tag": "a", "type": None, "href": "javascript:void(0)"},
    {"tag": "a", "type": None, "href": "http://www.paypal.com/reports/next"},
])
def test_a_next_control_that_would_submit_a_form_or_leave_paypal_is_never_pressed(press):
    el = _El("Next", aria="Next page", **press)
    assert not site.next_reports_page(_Footer(el)) and el.clicked == 0


@pytest.mark.parametrize("press", [
    {"tag": "button", "type": "button", "inForm": True},
    {"tag": "button", "type": None, "inForm": False},
    {"tag": "button", "type": "invalid", "inForm": False},
    {"tag": "button", "type": "BUTTON", "inForm": True},
    {"tag": "span", "type": None, "outer_href": "https://www.paypal.com/reports/accountStatements?p=2"},
    {"tag": "a", "type": None, "href": "https://www.paypal.com/reports/accountStatements?page=2"},
])
def test_a_plain_next_control_is_still_pressed(press):
    el = _El("Next", aria="Next page", **press)
    assert site.next_reports_page(_Footer(el)) and el.clicked == 1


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

class _AtReports:
    """A tab resting on the reports page, with nothing else to read."""
    url = site.REPORTS_PAGE


def _app(tmp_path, monkeypatch, found):
    cfg = json.loads((APP_DIR / "config.example.json").read_text(encoding="utf-8"))
    cfg.update({"owner": "Tester", "output_dir": str(tmp_path / "out"),
                "delay_min_seconds": 0, "delay_max_seconds": 0})
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setattr(paypal_docs.App, "page", lambda self: _AtReports())
    monkeypatch.setattr(paypal_docs.App, "_read_statements", lambda self, page: found)
    return paypal_docs.App(paypal_docs.build_parser().parse_args(["--config", str(path)]))


def _discover(tmp_path, monkeypatch, capsys, found):
    app = _app(tmp_path, monkeypatch, found)
    app.cmd_discover()
    return app, " ".join(capsys.readouterr().out.split())


@pytest.mark.parametrize("days, cutoff, first_made, second_made", [
    ("6/1/31 - 8/12/31", "Until 4:10 PM", "2031-08-11T20:10:00Z", "2031-08-12T20:10:00Z"),
    ("01.06.31 - 12.08.31", "Bis 16:10", "2031-08-11T20:10:00Z", "2031-08-12T20:10:00Z"),
    ("11/1/31 - 11/30/31", "Until 5:59 PM", "2031-12-01T01:59:00Z", "2031-12-01T06:59:00Z"),
    ("01.11.31 - 30.11.31", "", "2031-11-30T23:05:00Z", "2031-11-30T23:20:00Z"),
], ids=["US", "German", "running Pacific", "complete CET"])
def test_reports_that_may_differ_stop_before_the_table_draws_and_keep_the_saved_copy(
        tmp_path, monkeypatch, capsys, days, cutoff, first_made, second_made):
    first = dict(READY, duration=days, createdOn=first_made)
    second = dict(first, id="r2", createdOn={"value": second_made})
    unrelated = dict(READY, id="r3")
    page = _Page([])
    view = site.Reports(page)
    view.take([(200, [{"reports": [first, unrelated], "hasMore": True}])])
    view.take([(200, [{"reports": [second], "hasMore": False}])])
    page.answer = [f"PDF {days} {cutoff}"]
    app = _app(tmp_path, monkeypatch, site.listing_of(view))

    old, = site.listing_of(_view(first))
    app._record_rawdoc(old, site.REPORTS_PAGE)
    app.discovery.save()
    doc, = app._select()
    saved = app.paths.folder_for(doc.category) / "Saved statement.pdf"
    saved.write_bytes(b"%PDF- previously saved")
    doc.pdf_path, doc.pdf_filename = str(saved), saved.name
    app._record(doc, paypal_docs.State.COMPLETED)
    paths = app.paths.discovery_json, app.paths.progress_json, saved
    before = [p.read_bytes() for p in paths]
    app.args.yes = True
    monkeypatch.setattr(app, "process", lambda *_a, **_k: pytest.fail("reached downloads"))

    with pytest.raises(SystemExit):
        app.cmd_run("all")

    said = " ".join(capsys.readouterr().out.split())
    assert "may have been made while the period was still running" in said
    assert "Save each of them manually" in said
    assert app.stats["failed"] == 1
    assert app._already_done(doc)
    assert [p.read_bytes() for p in paths] == before
    assert len(app.discovery.data) == 1
    failure, = app.paths.diagnostics.glob("failure-*.json")
    facts = json.loads(failure.read_text(encoding="utf-8"))["extra"]["postmortem"]
    assert facts["unread"] == [{"reads_as": "unread same period",
                               "status": "ready", "type": "pdf", "period": "named"}]


@pytest.mark.parametrize("running_first", [True, False])
@pytest.mark.parametrize("made", ["2031-08-31T23:59:00Z", "2031-09-01T11:59:00Z", "2031-09-01"],
                         ids=["last day", "day after before noon UTC", "day after, no time"])
def test_one_report_made_by_the_day_after_the_period_ends_is_enough_to_stop_the_run(
        tmp_path, monkeypatch, running_first, made):
    running = dict(READY, createdOn=made)
    later = dict(READY, id="r2")
    rows = (running, later) if running_first else (later, running)
    app = _app(tmp_path, monkeypatch, site.listing_of(_view(*rows)))
    app.args.yes = True
    monkeypatch.setattr(app, "process", lambda *_a, **_k: pytest.fail("reached downloads"))

    with pytest.raises(SystemExit):
        app.cmd_run("all")

    assert app.discovery.data == {} and app.stats["failed"] == 1


@pytest.mark.parametrize("made, running", [
    ("2031-08-31", True),
    ("2031-09-01", True),
    ("2031-09-02", False),
    ("2031-09-01T11:59:00Z", True),
    ("2031-09-01T12:00:00Z", False),
    ("2031-09-01T12:00:30Z", False),
    ("2031-09-01 18:00:00Z", False),
    ("2031-09-01T18:00:00z", False),
    ("2031-09-01t18:00:00z", False),
    ("2031-02-29T20:00:00Z", False),
    ("2031-09-01T18:00:00.000+00:00", False),
    ({"value": "2031-09-01T19:00:00Z"}, False),
    ("2031-08-31T23:59:00Z", True),
    ("unknown", False),
])
def test_a_report_counts_as_possibly_running_until_noon_utc_the_day_after(made, running):
    """The last day ends by noon UTC the day after in every time zone, so a
    report the list says was made later is a whole period's (the review of
    the third round). Given only a day, the day after stays uncertain."""
    assert site._made_maybe_running(made, "2031-08-31") is running


@pytest.mark.parametrize("copies", [("2031-09-01T18:00:00Z", "2031-09-01T19:00:00Z"),
                                    ("2031-09-02", "2031-09-03")])
def test_whole_period_copies_made_after_it_ended_everywhere_are_one_statement(copies):
    first = dict(READY, createdOn=copies[0])
    second = dict(READY, id="r2", createdOn=copies[1])
    found = site.listing_of(_view(first, second))
    assert len(found) == 1 and not found.unread


def test_one_running_report_the_list_gives_twice_is_one_report():
    """A refresh can give the same report again with a field changed. It is
    the same report by its id, so it is not two copies (the review of the
    sixth round)."""
    running = dict(READY, createdOn="2031-08-31T20:00:00Z", action="DOWNLOAD")
    again = dict(running, action="Download")
    found = site.listing_of(_view(running, again))
    assert len(found) == 1 and not found.unread


def test_two_unsaved_running_reports_must_both_be_saved_by_hand(tmp_path, monkeypatch, capsys):
    first = dict(READY, duration="6/1/31 - 8/12/31 Until 4:10 PM", createdOn="2031-08-11")
    second = dict(first, id="r2", createdOn="2031-08-12")
    app = _app(tmp_path, monkeypatch, site.listing_of(_view(first, second)))

    with pytest.raises(SystemExit):
        app.cmd_discover()

    said = " ".join(capsys.readouterr().out.split())
    assert "Save each of them manually from PayPal's statements page" in said
    assert "this app takes" not in said
    assert app.discovery.data == {}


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


# -- a monthly list this app cannot read whole --------------------------------

@pytest.mark.parametrize("body", [
    {"data": {"statements": [{"year": "2031", "details": [{}]}]}},
    {"data": {"statements": [{"year": "2031", "details": [{"date": "2031-02"}]}]}},
    {"data": {"statements": [{"year": "2031", "details": "none"}]}},
    {"data": {"statements": ["x"]}},
    {"data": {"statements": {"a": 1}}},
    {"data": ["x"]},
    {"data": {"statements": [{"year": "2031", "details": [{"date": "20310201"}]},
                             {"year": "2030"}]}},                       # details missing
    {"data": {"statements": [{"year": "2031", "details": [{"date": "20310201"}]},
                             {"year": "2030", "details": None}]}},       # details null
    {"data": {"statements": [{"year": ["x"], "details": [{"date": "20310201"}]}]}},
    {"data": {"statements": [{"year": "2031", "details": [{"date": 20310201}]}]}},
])
def test_a_monthly_row_this_app_cannot_read_stops_the_run_and_never_falls_back(reports, body):
    with pytest.raises(site.ListUnread):
        site.collect_download_docs(_Page(_answer(body=body)))
    assert reports.asked == 0


def test_a_monthly_list_that_cannot_be_read_stops_discover_with_a_failure_file(
        tmp_path, monkeypatch, capsys, reports):
    app = _app(tmp_path, monkeypatch, None)
    monkeypatch.setattr(paypal_docs.App, "_read_statements",
                        lambda self, page: site.collect_download_docs(
                            _Page(_answer(body={"data": {"statements": [
                                {"year": "2031", "details": [{}]}]}}))))
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "did not hand over the statements list" in said
    assert app.discovery.data == {} and reports.asked == 0
    assert list((tmp_path / "out").rglob("failure-*.json")), "no failure file was written"


# -- the download path checks the list is whole -------------------------------

def _app_for_download(tmp_path, monkeypatch):
    return _app(tmp_path, monkeypatch, [])


@pytest.mark.parametrize("reload", [False, True], ids=["after discovery", "same URL reload"])
def test_a_second_page_that_fails_on_the_download_load_leaves_the_record_and_file(
        tmp_path, monkeypatch, capsys, reload):
    page = _Footer()
    app = _app_for_download(tmp_path, monkeypatch)
    app.args.redownload = True
    raw, = site.listing_of(_view(READY))
    app._record_rawdoc(raw, site.REPORTS_PAGE)
    doc, = app._select()
    saved = app.paths.folder_for(doc.category) / "Saved statement.pdf"
    saved.write_bytes(b"%PDF- saved copy")
    doc.pdf_path, doc.pdf_filename = str(saved), saved.name
    app._record(doc, paypal_docs.State.COMPLETED)
    paths = app.paths.discovery_json, app.paths.progress_json, saved
    before = [p.read_bytes() for p in paths]
    loads = []

    def open_(tab):
        view = _view(READY, more=True, page=tab)
        loads.append(view)
        return view

    def more(tab, view):
        view.forward += 1
        if len(loads) % 2 == 0:
            return view.take([(500, None)]) > 0
        return view.take([(200, [{"reports": [PENDING], "hasMore": False}])]) > 0

    monkeypatch.setattr(site, "open_reports", open_)
    monkeypatch.setattr(site, "more_reports", more)
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    monkeypatch.setattr(app, "check_session", lambda tab: None)
    monkeypatch.setattr(site, "statement_request", lambda *a, **k: pytest.fail("reached download"))
    app._reports = open_(page)
    assert site.read_through(page, app._reports)
    if reload:
        # The previous download used page one of the checked list. A reload
        # shows the same row but its own second page no longer comes.
        app._reports.current = 0
        app._reports.verified = True
        page.load += 1

    with pytest.raises(SystemExit):
        app.process([doc])

    assert "could not page" in capsys.readouterr().out
    assert len(loads) == 2 and loads[-1].unread == 1
    assert [p.read_bytes() for p in paths] == before
    assert set(app.paths.folder_for(doc.category).glob("*.pdf")) == {saved}


@pytest.mark.parametrize("on_first_page", [True, False])
def test_a_reopened_list_that_cannot_be_paged_to_its_end_stops_before_any_download(
        tmp_path, monkeypatch, on_first_page):
    app = _app_for_download(tmp_path, monkeypatch)
    view = _view(READY if on_first_page else PENDING, more=True)
    with pytest.raises(site.ReportsCutShort):
        app._whole_reports(_Footer(), view)


def test_a_list_paged_to_its_end_is_kept_for_the_press(
        tmp_path, monkeypatch):
    app = _app_for_download(tmp_path, monkeypatch)
    page = _Footer(_El("Previous page"))
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "open_reports", lambda page: pytest.fail("reloaded the checked list"))

    def more(page, view):
        view.forward += 1
        return view.take([(200, [{"reports": [PENDING], "hasMore": False}])]) > 0

    monkeypatch.setattr(site, "more_reports", more)
    view = _view(READY, more=True, page=page)
    assert app._whole_reports(page, view) is view
    assert view.whole and view.drawn == [PENDING]
    assert page.els[0].clicked == 0


def test_a_list_with_previous_that_stops_partway_through_is_not_used_for_downloads(
        tmp_path, monkeypatch):
    app = _app_for_download(tmp_path, monkeypatch)
    previous = _El("Previous page")
    page = _Footer()
    view = _view(READY, more=True, page=page)

    def more(page, view):
        if view.forward:
            return False
        view.forward += 1
        page.els = (previous,)
        return view.take([(200, [{"reports": [PENDING], "hasMore": True}])]) > 0

    monkeypatch.setattr(site, "more_reports", more)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "open_reports", lambda page: pytest.fail("reloaded a partial list"))

    with pytest.raises(site.ReportsCutShort):
        app._whole_reports(page, view)
    assert view.drawn == [PENDING] and not view.verified and previous.clicked == 0


def test_a_reload_that_says_more_follows_is_checked_though_an_earlier_load_was_whole(
        tmp_path, monkeypatch):
    """Discovery read every page. The list reloaded for the download says
    more follows and its next page cannot be reached, so nothing is pressed."""
    app = _app_for_download(tmp_path, monkeypatch)
    whole_before = _view(READY, more=False)
    assert whole_before.whole
    with pytest.raises(site.ReportsCutShort):
        app._whole_reports(_Footer(), _view(READY, more=True))     # the reloaded one


@pytest.mark.parametrize("aborted", [False, True], ids=["new document", "aborted"])
def test_a_list_answer_that_arrived_before_the_reload_is_never_taken_for_the_new_list(aborted):
    class ReloadingPage(_Footer):
        main_frame = object()

        def __init__(self):
            super().__init__()
            self.listeners = {}

        def on(self, event, handler):
            self.listeners[event] = handler

        def remove_listener(self, event, handler):
            del self.listeners[event]

        def goto(self, url, **kwargs):
            self.listeners["response"](SimpleNamespace(
                url=site.BASE + site.REPORTS_LIST_PATH, request=SimpleNamespace(method="POST"),
                status=200, headers={"content-type": "application/json"},
                json=lambda: [{"reports": [READY], "hasMore": False}]))
            if aborted:
                raise site.PlaywrightError("net::ERR_ABORTED")
            self.load += 1
            if "framenavigated" in self.listeners:
                self.listeners["framenavigated"](self.main_frame)

    page = ReloadingPage()
    assert not site.open_reports(page, wait_ms=0).listed
    assert page.listeners == {}


def test_a_fragment_added_after_the_list_arrives_keeps_the_answer():
    class FragmentPage(_Footer):
        main_frame = object()

        def __init__(self):
            super().__init__()
            self.listeners = {}

        def on(self, event, handler):
            self.listeners[event] = handler

        def remove_listener(self, event, handler):
            del self.listeners[event]

        def goto(self, url, **kwargs):
            self.load += 1
            self.navigate(url)
            self.listeners["response"](SimpleNamespace(
                url=site.BASE + site.REPORTS_LIST_PATH, request=SimpleNamespace(method="POST"),
                status=200, headers={"content-type": "application/json"},
                json=lambda: [{"reports": [READY], "hasMore": False}]))
            self.navigate(url + "#statements")

        def navigate(self, url):
            self.url = url
            if "framenavigated" in self.listeners:
                self.listeners["framenavigated"](self.main_frame)

    page = FragmentPage()
    view = site.open_reports(page, wait_ms=0)
    assert view.whole and view.drawn == [READY]
    assert page.listeners == {}


def test_a_reload_while_looking_for_a_row_does_not_mark_it_for_review(tmp_path, monkeypatch):
    page = _Footer()
    view = _view(READY, page=page)
    app = _app_for_download(tmp_path, monkeypatch)
    raw, = site.listing_of(view)
    app._record_rawdoc(raw, site.REPORTS_PAGE)
    doc, = app._select()
    app._record(doc, paypal_docs.State.FAILED, notes="Earlier attempt")
    before = app.progress.get(doc.key).copy()
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    app._reports = view

    def disappeared(*args, **kwargs):
        page.load += 1
        return None, site.NO_ROWS

    monkeypatch.setattr(site, "statement_request", disappeared)
    with pytest.raises(SystemExit):
        app.process([doc])
    assert app.progress.get(doc.key) == before


@pytest.mark.parametrize("row", [READY, PENDING], ids=["same page", "changed page"])
def test_returning_to_a_checked_page_requires_the_same_list(monkeypatch, row):
    el = _El("Previous page", tag="button", type="button")
    page = _PagingTable(el)
    page.rows = ["Jul 1, 2031 - Jul 31, 2031 PDF Processing"]
    view = _view(READY, more=True, page=page)
    view.take([(200, [{"reports": [PENDING], "hasMore": False}])])
    assert view.drawn == [PENDING]
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)

    def previous_page():
        el.clicked += 1
        page.rows = ["Aug 1, 2031 - Aug 31, 2031 PDF Download"]
        page.answer(200, [row], more=True)

    el.click = previous_page
    if row is READY:
        assert site.show_report_page(page, view, 0)
        assert view.drawn == [READY]
    else:
        ref = site.business_ref(site.listing_of(view)[0].href)
        with pytest.raises(site.ReportsCutShort):
            site.statement_request(page, ref, view)
    assert view.whole and el.clicked == 1


def test_a_list_holding_a_report_that_cannot_be_read_is_not_pressed_from(
        tmp_path, monkeypatch):
    app = _app_for_download(tmp_path, monkeypatch)
    with pytest.raises(site.ReportsCutShort):
        app._whole_reports(_Footer(), _view(READY, dict(READY, id="r9", reportStatus="Zorvex")))


def test_a_list_already_whole_and_readable_is_not_opened_again(tmp_path, monkeypatch):
    app = _app_for_download(tmp_path, monkeypatch)
    monkeypatch.setattr(site, "open_reports", lambda page: pytest.fail("reloaded the checked list"))
    view = _view(READY, more=False)
    assert app._whole_reports(_Footer(), view) is view


def test_the_run_stops_as_a_list_cut_short_when_a_download_meets_one(
        tmp_path, monkeypatch, capsys):
    app = _app_for_download(tmp_path, monkeypatch)
    monkeypatch.setattr(paypal_docs.App, "_business_view",
                        lambda self, page: _view(READY, more=True))
    monkeypatch.setattr(paypal_docs.App, "_on_its_site", lambda self: _Footer())
    ref = site.Period(start="2031-08-01", end="2031-08-31")
    from paypal_docs import Document
    doc = Document(category="Statement", date="2031-08-31", title="Monthly Statement - August 2031",
                   summary="Monthly Statement", href=ref.href(), confidence=1.0, row_index=0)
    app.discovery.data[doc.key] = doc.to_dict()
    with pytest.raises(SystemExit):
        app.process([doc])
    said = " ".join(capsys.readouterr().out.split())
    assert "could not page" in said
    assert not list((tmp_path / "out").rglob("*.pdf"))


# -- Diagnose presses nothing -------------------------------------------------

def test_diagnose_on_the_reports_fallback_never_pages_forward_and_says_whether_more_follows(
        tmp_path, monkeypatch):
    seen = {}

    def read(page, landed="", page_forward=True):
        seen["page_forward"] = page_forward
        return site.listing_of(_view(READY, more=True))
    monkeypatch.setattr(site, "business_statements", read)
    monkeypatch.setattr(site, "more_reports",
                        lambda *a, **k: pytest.fail("Diagnose paged forward"))
    monkeypatch.setattr(site, "next_reports_page",
                        lambda *a, **k: pytest.fail("Diagnose pressed a control"))
    app = _app(tmp_path, monkeypatch, None)
    monkeypatch.setattr(paypal_docs.App, "page", lambda self: _DiagPage())
    monkeypatch.setattr(site, "goto_documents", lambda page, fresh=False: True)
    monkeypatch.setattr(site, "survey", lambda page: ({}, None))
    monkeypatch.setattr(site, "_listed", lambda page: [])
    monkeypatch.setattr(site, "expand_all", lambda page: None)
    monkeypatch.setattr(site, "scroll_full_page", lambda page: None)
    app.cmd_diagnose()
    out = json.loads(next((tmp_path / "out").rglob("diagnose-documents.json")).read_text("utf-8"))
    assert seen["page_forward"] is False
    assert out["reports_page_used"] is True and out["reports_more_follow"] is True


class _DiagPage:
    url = "https://www.paypal.com/myaccount/statements/monthly"

    def title(self): return ""
    def wait_for_timeout(self, _ms): pass

    def locator(self, *_):
        class _L:
            def count(self): return 0
            def all_inner_texts(self): return []
        return _L()

    def get_by_role(self, _r):
        return self.locator()


@pytest.mark.parametrize("answer, months", [
    (_answer(body=MONTHLY), 1),
    (_answer(body={"data": {"statements": []}}), 0),
    (_answer(404), 0),
    (_answer(410), 0),
    (dict(_answer(403), ct="text/html"), 0),
], ids=["with statements", "empty monthly list", "404", "410", "HTML 403"])
def test_diagnose_uses_one_monthly_list_for_the_survey_documents_and_samples(
        tmp_path, monkeypatch, reports, answer, months):
    app = _app(tmp_path, monkeypatch, None)
    page = _Page(answer)
    monkeypatch.setattr(app, "page", lambda: page)
    app.cmd_diagnose()
    out = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text("utf-8"))

    assert out["survey"]["api"]["statements"]["months"] == months
    assert len(out["documents_recognized"]) == 1
    assert out["rows_collected"] == len(out["samples"]) == months
    if months:
        assert out["samples"][0]["category"] == "Statement"
    assert reports.asked == 1 - months
    assert page.calls == [site.LIST_API]


def test_diagnose_keeps_a_refused_monthly_answer(tmp_path, monkeypatch, reports):
    class Page(_Page):
        def evaluate(self, js, url):
            answer = super().evaluate(js, url)
            self.answer = _answer(body=MONTHLY)
            return answer

    app = _app(tmp_path, monkeypatch, None)
    page = Page(_answer(503))
    monkeypatch.setattr(app, "page", lambda: page)
    app.cmd_diagnose()
    out = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text("utf-8"))

    assert out["survey"]["api"]["statements"]["status"] == 503
    assert not out.get("documents_recognized") and not out.get("samples")
    assert reports.asked == 0
    assert page.calls == [site.LIST_API]


def test_a_file_that_cannot_be_read_back_is_logged_by_its_type_only(monkeypatch, tmp_path, caplog):
    href = "https://www.paypal.com/reports/apis/rux/reports/download/x"
    monkeypatch.setattr(site.blob_capture, "saved_links", lambda page: [href])
    secret = tmp_path / "Zorvexquill-home" / "s.pdf.asking"

    def asked(page, answers, held, is_safe):
        raise PermissionError(13, "denied", str(secret))
    monkeypatch.setattr(site.capture, "ask_again", asked)
    with caplog.at_level("INFO"):
        assert site.taken_from_the_page(object(), tmp_path / "s.pdf") is None
    assert "PermissionError" in caplog.text
    assert "Zorvexquill" not in caplog.text and "denied" not in caplog.text


def test_a_row_that_cannot_be_read_beside_a_readable_one_records_nothing_and_stops(
        tmp_path, monkeypatch, capsys):
    found = site.listing_of(_view(READY, dict(READY, id="r9", reportStatus="Zorvex"), more=False))
    assert found.whole and found.unread
    app = _app(tmp_path, monkeypatch, found)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert app.discovery.data == {}
    assert list((tmp_path / "out").rglob("failure-*.json"))
    assert "zorvex" not in " ".join(
        p.read_text("utf-8") for p in (tmp_path / "out").rglob("failure-*.json")).lower()


class _Row:
    def __init__(self, els):
        self.els = els

    def locator(self, _sel):
        return _Footer(*self.els)


class _Table(_Footer):
    def __init__(self, els):
        super().__init__(*els)
        self.row = _Row(els)

    def locator(self, sel):
        if sel == "input[type='password']":
            return _Footer()
        return self

    def nth(self, _i):
        return self.row


class _PagingTable(_Table):
    def __init__(self, *els):
        super().__init__(els)
        self.listeners = {}
        self.rows = []

    def evaluate(self, js, *args):
        if js == site.ROWS_JS:
            return self.rows
        return super().evaluate(js)

    def locator(self, sel):
        if sel == site.PAGINATION_SELECTOR:
            return _Footer(*self.els)
        return super().locator(sel)

    def on(self, event, handler):
        self.listeners[event] = handler

    def remove_listener(self, event, handler):
        del self.listeners[event]

    def answer(self, status, rows=(), more=False):
        self.listeners["response"](SimpleNamespace(
            url=site.BASE + site.REPORTS_LIST_PATH, request=SimpleNamespace(method="POST"),
            status=status, headers={"content-type": "application/json"},
            json=lambda: [{"reports": list(rows), "hasMore": more}]))


@pytest.mark.parametrize("start", [site.STATEMENTS_PAGE, site.REPORTS_PAGE],
                         ids=["different URL", "same URL"])
def test_a_reports_list_that_renders_before_the_navigation_times_out_is_kept(start):
    class SlowPage(_PagingTable):
        def goto(self, url, **kwargs):
            self.url = url
            self.load += 1
            self.rows = ["Aug 1, 2031 - Aug 31, 2031 PDF Download"]
            self.answer(200, [READY])
            raise site.PlaywrightError("Timeout waiting for DOMContentLoaded")

    page = SlowPage()
    page.url = start
    view = site.open_reports(page, wait_ms=1000)

    assert view.whole and view.drawn == [READY]
    assert view.seen == 1 and view.on_load(page)
    assert page.listeners == {}


@pytest.mark.parametrize("first_answer", [False, True], ids=["no first answer", "first answer"])
def test_a_redirect_after_the_reports_page_loads_uses_the_answer_from_the_new_document(first_answer):
    class RedirectingPage(_PagingTable):
        answered = False

        def goto(self, url, **kwargs):
            self.url = url
            if first_answer:
                self.answer(200, [PENDING])

        def wait_for_timeout(self, _ms):
            if self.load == 1:
                self.load += 1
                self.url += "?redirected=1"
            elif not self.answered:
                self.answered = True
                self.answer(200, [READY])

    page = RedirectingPage()
    view = site.open_reports(page, wait_ms=2000)

    assert view.whole and view.drawn == [READY]
    assert view.seen == 1 and view.on_load(page)
    assert page.listeners == {}


@pytest.mark.parametrize("suffix", ["?page=2", "/page/2"], ids=["query", "new path"])
def test_a_next_link_that_loads_a_new_document_keeps_its_list_answer(suffix):
    href = site.REPORTS_PAGE + suffix
    next_link = _El("Next", tag="a", type=None, href=href)
    page = _PagingTable(next_link)
    second = dict(PENDING, reportStatus="Ready")

    def open_first(url, **kwargs):
        page.url = url
        page.answer(200, [READY], more=True)

    def open_next():
        page.answer(200, [READY], more=True)
        page.url = href
        page.load += 1
        page.answer(200, [second])

    page.goto = open_first
    next_link.click = open_next

    found = site.business_statements(page)

    assert found.whole and len(found) == 2
    assert found.view.drawn == [second] and found.view.on_load(page)
    assert found.view.seen == 2 and found.view.forward == 1
    assert page.listeners == {}


def test_a_previous_link_that_loads_a_new_document_can_reach_download(monkeypatch):
    first, last = site.REPORTS_PAGE, site.REPORTS_PAGE + "?page=2"
    next_link = _El("Next", tag="a", type=None, href=last)
    previous = _El("Previous", tag="a", type=None, href=first)
    download = _El("Download")
    page = _PagingTable(download)
    second = dict(PENDING, reportStatus="Ready")

    def open_first(url, **kwargs):
        page.url = url
        page.load += 1
        page.rows, page.els = ["Aug 1, 2031 - Aug 31, 2031 PDF Download"], (next_link,)
        page.answer(200, [READY], more=True)

    def open_next():
        page.url = last
        page.load += 1
        page.rows, page.els = ["Jul 1, 2031 - Jul 31, 2031 PDF Download"], (previous,)
        page.answer(200, [second])

    def open_previous():
        page.answer(200, [second])
        open_first(first)

    page.goto = open_first
    next_link.click, previous.click = open_next, open_previous
    download.click = lambda timeout: setattr(download, "clicked", download.clicked + 1)
    monkeypatch.setattr(site, "_table_drawn", lambda tab: bool(tab.rows))
    monkeypatch.setattr(site.blob_capture, "arm", lambda tab: None)

    found = site.business_statements(page)
    assert found.whole and len(found) == 2 and found.view.drawn == [second]
    ref = site.business_ref(found[0].href)
    request, why = site.statement_request(page, ref, found.view)
    assert request is not None, why
    request.trigger()
    assert download.clicked == 1 and found.view.drawn == [READY] and found.view.on_load(page)
    assert page.listeners == {}


def test_previous_can_return_to_the_checked_rows_from_cache(monkeypatch):
    previous = _El("Previous", aria="Previous page")
    page = _PagingTable()
    first_rows = ["Aug 1, 2031 - Aug 31, 2031 PDF Download"]
    page.rows = first_rows
    view = _view(READY, more=True, page=page)

    def next_page(tab):
        tab.rows = ["Jul 1, 2031 - Jul 31, 2031 PDF Processing"]
        tab.answer(200, [PENDING])
        return True

    monkeypatch.setattr(site, "next_reports_page", next_page)
    assert site.read_through(page, view)
    page.els = (previous,)
    waits = []

    def wait(ms):
        waits.append(ms)
        if len(waits) == 2:
            page.rows = first_rows

    page.wait_for_timeout = wait
    assert site.show_report_page(page, view, 0)
    assert previous.clicked == 1 and view.drawn == [READY]


def test_next_can_return_to_the_checked_last_page_from_cache():
    next_button, previous = _El("Next"), _El("Previous")
    page = _PagingTable(next_button)
    first_rows = ["Aug 1, 2031 - Aug 31, 2031 PDF Download"]
    second_rows = ["Jul 1, 2031 - Jul 31, 2031 PDF Download"]
    second = dict(PENDING, reportStatus="Ready")
    page.rows = first_rows
    view = _view(READY, more=True, page=page)

    def next_page():
        next_button.clicked += 1
        page.rows, page.els = second_rows, (previous,)
        if next_button.clicked == 1:
            page.answer(200, [second])

    def previous_page():
        page.rows, page.els = first_rows, (next_button,)

    next_button.click, previous.click = next_page, previous_page
    assert site.read_through(page, view)
    assert site.show_report_page(page, view, 0)
    assert site.show_report_page(page, view, 1)
    assert next_button.clicked == 2 and view.drawn == [second]
    assert page.listeners == {}


def test_a_loading_row_is_not_checked_and_the_last_page_can_be_redrawn():
    next_button, previous = _El("Next"), _El("Previous")
    page = _PagingTable(next_button)
    first_rows = ["Aug 1, 2031 - Aug 31, 2031 PDF Download"]
    second_rows = ["Jul 1, 2031 - Jul 31, 2031 PDF Processing"]
    page.rows = first_rows
    view = _view(READY, more=True, page=page)
    waited = 0

    def next_page():
        next_button.clicked += 1
        page.rows, page.els = ["Loading"], (previous,)
        page.answer(200, [PENDING])

    def previous_page():
        page.rows, page.els = first_rows, (next_button,)

    def wait(ms):
        nonlocal waited
        if next_button.clicked == 2:
            waited += ms
            if waited > 500 + site.REPORTS_SETTLE_MS:
                page.rows = second_rows

    next_button.click, previous.click = next_page, previous_page
    page.wait_for_timeout = wait
    assert site.read_through(page, view)
    assert site.show_report_page(page, view, 0)
    assert site.show_report_page(page, view, 1)
    assert 1 not in view.checked_rows
    assert page.rows == second_rows and view.drawn == [PENDING]


@pytest.mark.parametrize("redraw", [True, False], ids=["late redraw", "no redraw"])
def test_previous_waits_for_the_checked_table_or_stops_without_changing_the_record(
        tmp_path, monkeypatch, capsys, redraw):
    download, previous = _El("Download"), _El("Previous")
    page = _PagingTable(download)
    first_rows = ["Aug 1, 2031 - Aug 31, 2031 PDF Download"]
    page.rows = first_rows
    view = _view(READY, more=True, page=page)

    def next_page(tab):
        tab.rows = ["Jul 1, 2031 - Jul 31, 2031 PDF Processing"]
        tab.els = (previous,)
        tab.answer(200, [PENDING])
        return True

    def previous_page():
        previous.clicked += 1
        page.answer(200, [READY], more=True)

    def wait(ms):
        nonlocal waited
        if previous.clicked:
            waited += ms
            if redraw and waited > 500 + site.REPORTS_SETTLE_MS:
                page.rows, page.els = first_rows, (download,)

    waited = 0
    previous.click = previous_page
    page.wait_for_timeout = wait
    download.click = lambda timeout=None: setattr(download, "clicked", download.clicked + 1)
    monkeypatch.setattr(site, "next_reports_page", next_page)
    monkeypatch.setattr(site, "_table_drawn", lambda tab: bool(tab.rows))
    monkeypatch.setattr(site.blob_capture, "arm", lambda tab: None)
    app = _app_for_download(tmp_path, monkeypatch)
    app._reports = view
    app._dl_dir = tmp_path
    raw, = site.listing_of(view)
    app._record_rawdoc(raw, site.REPORTS_PAGE)
    doc, = app._select()
    app._record(doc, paypal_docs.State.FAILED, notes="Earlier attempt")
    paths = app.paths.progress_json, app.paths.discovery_json
    before = [p.read_bytes() for p in paths]
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    pdf = text_pdf(["PayPal", "Statement period 08/01/2031 to 08/31/2031"])

    def deliver(tab, request, path, **kwargs):
        request.trigger()
        return paypal_docs.delivery.place(pdf, path, expect=request.expect)

    monkeypatch.setattr(paypal_docs.delivery, "deliver", deliver)
    if redraw:
        app.process([doc])
        saved, = app.paths.folder_for(doc.category).glob("*.pdf")
        assert saved.read_bytes() == pdf and download.clicked == 1
        assert view.current == 0
    else:
        with pytest.raises(SystemExit):
            app.process([doc])
        assert "could not page" in capsys.readouterr().out
        assert [p.read_bytes() for p in paths] == before
        assert not list(app.paths.folder_for(doc.category).glob("*.pdf"))
        assert download.clicked == 0 and view.current == 1
    assert previous.clicked == 1


@pytest.mark.parametrize("first_icon", ["«", "<<", "‹‹"])
def test_icon_only_previous_steps_back_one_page_past_the_first_button(first_icon):
    first, previous = _El(first_icon), _El("‹")
    page = _PagingTable(first, previous)
    pages = [READY, PENDING, CSV]
    rows = [["August"], ["July"], ["June"]]
    view = _view(READY, more=True, page=page)
    view.take([(200, [{"reports": [PENDING], "hasMore": True}]),
               (200, [{"reports": [CSV], "hasMore": False}])])
    view.checked_rows = dict(enumerate(rows))
    page.rows = rows[2]
    current = 2

    def go(index):
        nonlocal current
        current = index
        page.rows = rows[index]
        page.answer(200, [pages[index]], more=True)

    def first_page():
        first.clicked += 1
        go(0)

    def previous_page():
        previous.clicked += 1
        go(current - 1)

    first.click, previous.click = first_page, previous_page
    assert site.show_report_page(page, view, 0)
    assert first.clicked == 0 and previous.clicked == 2
    assert view.drawn == [READY] and page.rows == rows[0]


@pytest.mark.parametrize("last_page", [False, True], ids=["first page", "last page"])
def test_an_undrawn_table_on_a_next_only_reload_stops_and_keeps_the_record(
        tmp_path, monkeypatch, capsys, last_page):
    page = _PagingTable()
    page.rows = ["Aug 1, 2031 - Aug 31, 2031 PDF Download"]
    view = _view(READY, more=True, page=page)
    second = dict(PENDING, reportStatus="Ready")
    app = _app_for_download(tmp_path, monkeypatch)
    raw, = site.listing_of(_view(second) if last_page else view)
    app._record_rawdoc(raw, site.REPORTS_PAGE)
    doc, = app._select()
    app._record(doc, paypal_docs.State.FAILED, notes="Earlier attempt")
    paths = app.paths.progress_json, app.paths.discovery_json
    before = [p.read_bytes() for p in paths]
    app._reports = view
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    monkeypatch.setattr(site, "_table_drawn", lambda tab: bool(tab.rows))
    monkeypatch.setattr(paypal_docs.delivery, "deliver",
                        lambda *a, **k: pytest.fail("reached downloads"))

    paged = []

    def next_page(tab):
        paged.append(tab.load)
        if tab.load == 1:
            tab.rows = ["Jul 1, 2031 - Jul 31, 2031 PDF Download"]
        tab.answer(200, [second])
        return True

    def reopen(tab):
        tab.load += 1
        tab.rows = []
        return _view(READY, more=True, page=tab)

    monkeypatch.setattr(site, "next_reports_page", next_page)
    monkeypatch.setattr(site, "open_reports", reopen)

    with pytest.raises(SystemExit):
        app.process([doc])

    assert page.load == 2
    assert paged == ([1, 2] if last_page else [1])
    assert "could not page" in capsys.readouterr().out
    assert [p.read_bytes() for p in paths] == before


def test_resume_reloads_a_next_only_list_for_a_statement_on_an_earlier_page(tmp_path, monkeypatch):
    july = dict(PENDING, reportStatus="Ready")
    download = _El("Download")
    page = _PagingTable(download)
    july_rows = ["Jul 1, 2031 - Jul 31, 2031 PDF Download"]
    august_rows = ["Aug 1, 2031 - Aug 31, 2031 PDF Download"]
    page.rows = july_rows
    app = _app_for_download(tmp_path, monkeypatch)
    for raw in site.listing_of(_view(july, READY)):
        app._record_rawdoc(raw, site.REPORTS_PAGE)
    docs = app._select()
    for doc in docs:
        app._record(doc, paypal_docs.State.FAILED, notes="Earlier attempt")
    paypal_docs.listing.read_whole(app)
    app._reports = _view(july, more=True, page=page)
    app._dl_dir = tmp_path
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    monkeypatch.setattr(site, "_table_drawn", lambda tab: bool(tab.rows))
    monkeypatch.setattr(site.blob_capture, "arm", lambda tab: None)

    def next_page(tab):
        tab.rows = august_rows
        tab.answer(200, [READY])
        return True

    def reopen(tab):
        tab.load += 1
        tab.rows = july_rows
        return _view(july, more=True, page=tab)

    presses = []
    pdfs = {
        tuple(august_rows): text_pdf(["PayPal", "Statement period 08/01/2031 to 08/31/2031"]),
        tuple(july_rows): text_pdf(["PayPal", "Statement period 07/01/2031 to 07/31/2031"]),
    }
    download.click = lambda timeout=None: presses.append(page.rows)

    def deliver(tab, request, path, **kwargs):
        request.trigger()
        return paypal_docs.delivery.place(pdfs[tuple(tab.rows)], path, expect=request.expect)

    monkeypatch.setattr(site, "next_reports_page", next_page)
    monkeypatch.setattr(site, "open_reports", reopen)
    monkeypatch.setattr(paypal_docs.delivery, "deliver", deliver)

    app.cmd_resume()

    assert [app.progress.get(doc.key)["state"] for doc in docs] == [
        paypal_docs.State.COMPLETED.value, paypal_docs.State.COMPLETED.value]
    assert presses == [august_rows, july_rows]
    assert page.load == 3


@pytest.mark.parametrize("later", ["failed", "failed then readable", "added running copy"])
def test_resume_on_a_next_only_list_stops_if_the_later_page_fails_or_changes(
        tmp_path, monkeypatch, later):
    page = _PagingTable(_El("Download"))
    first = dict(READY, createdOn="2031-08-30T20:10:00Z")
    target = dict(PENDING, reportStatus="Ready")
    copy = dict(first, id="r3")
    view = _view(first, more=True, page=page)
    app = _app_for_download(tmp_path, monkeypatch)
    raw, = site.listing_of(_view(target))
    app._record_rawdoc(raw, site.REPORTS_PAGE)
    doc, = app._select()
    app._record(doc, paypal_docs.State.FAILED, notes="Earlier attempt")
    before = app.paths.progress_json.read_bytes()
    app._reports = view
    app._dl_dir = tmp_path
    monkeypatch.setattr(app, "_on_its_site", lambda: page)
    monkeypatch.setattr(site, "_table_drawn", lambda page: True)
    monkeypatch.setattr(site.blob_capture, "arm", lambda page: None)
    monkeypatch.setattr(paypal_docs.delivery, "deliver",
                        lambda *a, **k: pytest.fail("reached downloads"))

    def next_page(tab):
        if tab.load == 1:
            tab.answer(200, [target])
        else:
            if later.startswith("failed"):
                tab.answer(500)
            if later != "failed":
                rows = [target, copy] if later == "added running copy" else [target]
                tab.answer(200, rows)
                tab.rows = ["Jul 1, 2031 - Jul 31, 2031 PDF Download"]
        return True

    def reopen(tab):
        tab.load += 1
        return _view(first, more=True, page=tab)

    monkeypatch.setattr(site, "next_reports_page", next_page)
    monkeypatch.setattr(site, "open_reports", reopen)
    with pytest.raises(site.ReportsCutShort):
        app._take_business(page, doc, site.business_ref(doc.href), tmp_path / "s.pdf")
    assert page.load == 2
    assert app.paths.progress_json.read_bytes() == before
    assert not (tmp_path / "s.pdf").exists()


@pytest.mark.parametrize("same_page", [True, False], ids=["same page", "changed page"])
def test_a_forward_only_list_reloads_and_checks_page_one_before_pressing_download(
        tmp_path, monkeypatch, same_page):
    app = _app_for_download(tmp_path, monkeypatch)
    el = _El("Download")
    el.click = lambda timeout=None: setattr(el, "clicked", el.clicked + 1)
    page = _Table([el])
    view = _view(READY, more=True, page=page)

    def more(page, view):
        view.forward += 1
        return view.take([(200, [{"reports": [PENDING], "hasMore": False}])]) > 0

    def reopen(page):
        page.load += 1
        return _view(READY if same_page else PENDING, more=True, page=page)

    monkeypatch.setattr(site, "more_reports", more)
    monkeypatch.setattr(site, "open_reports", reopen)
    monkeypatch.setattr(site, "_table_drawn", lambda page: True)
    monkeypatch.setattr(site, "_drawn_rows", lambda page: ["Aug 1, 2031 - Aug 31, 2031 Download"])
    monkeypatch.setattr(site.blob_capture, "arm", lambda page: None)
    if same_page:
        checked = app._whole_reports(page, view)
        ref = site.business_ref(site.listing_of(view)[0].href)
        request, why = site.statement_request(page, ref, checked)
        assert request is not None, why
        request.trigger()
        assert el.clicked == 1 and page.load == 2
    else:
        with pytest.raises(site.ReportsCutShort):
            app._whole_reports(page, view)
        assert el.clicked == 0 and page.load == 2


@pytest.mark.parametrize("copies", ["whole", "expired", "unknown creation", "single running"])
def test_reports_that_can_be_taken_keep_one_record_and_one_download(tmp_path, monkeypatch, copies):
    shown = "01.08.31 - 31.08.31"
    el = _El("Download", tag="button", type="button")
    el.click = lambda timeout=None: setattr(el, "clicked", el.clicked + 1)
    tab = _Table([el])
    tab.url = site.REPORTS_PAGE
    tab.rows = [f"{shown} PDF Download"]
    monkeypatch.setattr(site, "_drawn_rows", lambda page: page.rows)
    monkeypatch.setattr(site, "_table_drawn", lambda page: True)
    monkeypatch.setattr(site.blob_capture, "arm", lambda page: True)

    first = dict(READY, createdOn="2031-09-02T00:00:00Z")
    second = dict(READY, id="r2")
    if copies == "single running":
        first["createdOn"] = "2031-08-30T20:29:00Z"
        tab.rows = [f"{shown} Bis 20:29 PDF Download"]
    elif copies == "unknown creation":
        del first["createdOn"]
        first["duration"] += " Until 8:29 PM"
        second["createdOn"] = "unknown"
    view = site.Reports(tab)
    view.load = tab.load
    view.take([(200, [{"reports": [first], "hasMore": copies != "single running"}])])
    if copies != "single running":
        view.take([(200, [{"reports": [second], "hasMore": copies == "expired"}])])
    if copies == "expired":
        expired = dict(READY, id="r3", reportStatus="Expired", createdOn="2031-08-31T20:29:00Z")
        tab.rows = [f"{shown} Bis 20:29 PDF Expired"]
        view.take([(200, [{"reports": [expired], "hasMore": False}])])
        tab.rows = [f"{shown} PDF Download"]

    app = _app(tmp_path, monkeypatch, site.listing_of(view))
    monkeypatch.setattr(app, "_on_its_site", lambda: tab)
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app, "_business_view", lambda page: view)
    monkeypatch.setattr(site, "show_report_page", lambda page, view, target: True)
    pdf = text_pdf(["PayPal", "Statement period 08/01/2031 to 08/31/2031"])

    def deliver(page, request, path, **kwargs):
        request.trigger()
        return paypal_docs.delivery.place(pdf, path, expect=request.expect)

    monkeypatch.setattr(paypal_docs.delivery, "deliver", deliver)
    app._dl_dir = tmp_path
    app.args.yes = True
    app.cmd_run("all")

    doc, = app._select()
    saved, = app.paths.folder_for(doc.category).glob("*.pdf")
    assert saved.read_bytes() == pdf and el.clicked == 1
    assert app._already_done(doc)


def test_reports_with_different_end_times_are_saved_beside_the_existing_report(
        tmp_path, monkeypatch):
    dates = "01.08.31 - 31.08.31"
    times = ["20:29", "21:29"]
    timed = [dict(READY, id=f"r{i}", duration=f"{dates} Bis {end}")
             for i, end in enumerate(times, 2)]
    controls = [_El("Herunterladen") for _ in times]
    pressed = []
    for end, control in zip(times, controls):
        control.click = lambda timeout=None, end=end: pressed.append(end)
    tab = _Table(controls)
    table_rows = [_Row([control]) for control in controls]
    monkeypatch.setattr(tab, "nth", lambda i: table_rows[i])
    rows = [f"{dates}\nBis {end} PDF Bereit Herunterladen" for end in times]
    monkeypatch.setattr(site, "_drawn_rows", lambda page: rows)
    monkeypatch.setattr(site, "_table_drawn", lambda page: True)
    monkeypatch.setattr(site.blob_capture, "arm", lambda page: True)
    monkeypatch.setattr(site, "show_report_page", lambda page, view, target: True)
    view = _view(*reversed(timed), READY, page=tab)
    app = _app(tmp_path, monkeypatch, site.listing_of(view))
    monkeypatch.setattr(app, "_on_its_site", lambda: tab)
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app, "_business_view", lambda page: view)

    old_key = "Statement:2031-08-31:Monthly Statement - August 2031:Unnamed"
    old_raw, = site.listing_of(_view(READY))
    app._record_rawdoc(old_raw, site.REPORTS_PAGE)
    old, = app._select()
    assert old.key == old_key
    folder = app.paths.folder_for(old.category)
    saved = folder / "2031-08-31 PayPal Monthly Statement.pdf"
    old_pdf = text_pdf(["PayPal", "Statement period 01.08.2031 to 31.08.2031"])
    saved.write_bytes(old_pdf)
    old.pdf_path, old.pdf_filename = str(saved), saved.name
    app._record(old, paypal_docs.State.COMPLETED)
    old_record = app.progress.get(old_key).copy()

    pdfs = {end: text_pdf(["PayPal", f"Zeitraum 01.08.2031 bis 31.08.2031 Bis {end}"])
            for end in times}

    def deliver(page, request, path, **kwargs):
        request.trigger()
        return paypal_docs.delivery.place(pdfs[pressed[-1]], path, expect=request.expect)

    monkeypatch.setattr(paypal_docs.delivery, "deliver", deliver)
    app._dl_dir = tmp_path
    app.args.yes = True
    app.cmd_run("all")

    assert pressed == times[::-1]
    assert app.progress.get(old_key) == old_record
    assert len(app.progress.data) == 3
    assert {r["period"] for r in app.progress.data.values()} == {
        "2031-08-01 to 2031-08-31", *(f"2031-08-01 to 2031-08-31 {end}" for end in times)}
    for end in times:
        filename = f"2031-08-31 PayPal Monthly Statement 2031-08-01 {end.replace(':', '-')}.pdf"
        assert (folder / filename).read_bytes() == pdfs[end]
    assert saved.read_bytes() == old_pdf
    assert site.choose_row(rows + [f"{dates} PDF Bereit Herunterladen"],
                           site.business_ref(old.href)) == (2, 2, "")
    app.cmd_run("all")
    assert pressed == times[::-1]


def test_a_timed_row_already_named_by_the_list_is_not_the_date_only_reports_row(monkeypatch):
    dates = "01.08.31-31.08.31"
    timed = dict(READY, id="r2", duration=f"{dates} Bis 21:29")
    control = _El("Herunterladen")
    tab = _Table([control])
    view = _view(READY, timed, page=tab)
    timed_row = f"{dates} Bis 21:29 PDF Herunterladen"
    tab.rows = [timed_row]
    monkeypatch.setattr(site, "show_report_page", lambda page, view, target: True)
    monkeypatch.setattr(site, "_table_drawn", lambda page: True)
    monkeypatch.setattr(site, "_drawn_rows", lambda page: page.rows)
    monkeypatch.setattr(site.blob_capture, "arm", lambda page: None)

    request, why = site.statement_request(tab, site.period_of(timed), view)
    assert request is not None, why
    assert site.statement_request(tab, site.period_of(READY), view) == (None, site.NO_ROW)
    tab.rows = [f"{dates} PDF Herunterladen"]
    request, why = site.statement_request(tab, site.period_of(READY), view)
    assert request is not None, why
    tab.rows = [timed_row]
    with pytest.raises(RuntimeError, match="the rows no longer choose"):
        request.trigger()
    assert not control.clicked
    tab.rows = [f"{dates} Bis 20:29 {timed_row}"]
    assert site.statement_request(tab, site.period_of(timed), view) == (None, site.NO_ROW)


def test_a_table_cutoff_must_still_match_at_the_press(monkeypatch):
    dates = "01.08.31-31.08.31"
    control = _El("Herunterladen")
    monkeypatch.setattr(control, "click", lambda timeout=None: pytest.fail("pressed another report"))
    tab = _Table([control])
    tab.rows = [f"{dates} Bis 20:29 PDF Herunterladen"]
    view = _view(READY, page=tab)
    monkeypatch.setattr(site, "show_report_page", lambda page, view, target: True)
    monkeypatch.setattr(site, "_table_drawn", lambda page: True)
    monkeypatch.setattr(site, "_drawn_rows", lambda page: page.rows)
    monkeypatch.setattr(site.blob_capture, "arm", lambda page: None)

    request, why = site.statement_request(tab, site.period_of(READY), view)
    assert request is not None, why
    tab.rows = [f"{dates} Bis 21:29 PDF Herunterladen"]
    with pytest.raises(RuntimeError, match="the rows no longer choose"):
        request.trigger()


@pytest.mark.parametrize("printed,rival_status,cutoff_in,outcome", [
    (" Bis 21:29", "Ready", "list", "destroy"),
    (" Bis 21:29", "", "list", "review"),
    ("\n01.07.2031 bis 31.07.2031 Bis 20:29", "Ready", "list", "review"),
    (" Bis 20:29\n01.08.2031 bis 31.08.2031 Bis 21:29", "Ready", "list", "review"),
    (" Bis 21:29", "", "table", "destroy"),
    (" Bis 21:29", "Ready", "PDF", "destroy"),
    (" Bis 21:29", "Expired", "PDF", "destroy"),
    (" Bis 20:29\n01.08.2031 bis 31.08.2031 Bis 21:29", "Ready", "PDF", "unclear"),
])
def test_a_pdf_must_not_pass_on_shared_days_when_its_cutoff_disagrees_or_is_unclear(
        tmp_path, monkeypatch, printed, rival_status, cutoff_in, outcome):
    dates = "01.08.31-31.08.31"
    target = dict(READY, duration=f"{dates} Bis 20:29") if cutoff_in == "list" else READY
    rival = dict(READY, id="r2", duration=f"{dates} Bis 21:29", reportStatus=rival_status)
    tab = _Table([_El("Herunterladen")])
    view = _view(*([target, rival] if rival_status else [target]), page=tab)
    app = _app(tmp_path, monkeypatch, site.listing_of(view))
    app.config["refuse_wrong_documents"] = outcome != "review"
    app.cmd_discover()
    doc = app._select()[0]
    monkeypatch.setattr(app, "_business_view", lambda page: view)
    monkeypatch.setattr(site, "show_report_page", lambda page, view, target: True)
    monkeypatch.setattr(site, "_table_drawn", lambda page: True)
    shown = dates if cutoff_in == "PDF" else f"{dates} Bis 20:29"
    monkeypatch.setattr(site, "_drawn_rows", lambda page: [f"{shown} PDF Herunterladen"])
    pdf = text_pdf(["PayPal", *f"Zeitraum 01.08.2031 bis 31.08.2031{printed}".splitlines()])

    def deliver(page, request, path, **kwargs):
        return paypal_docs.delivery.place(pdf, path, expect=request.expect, rivals=kwargs["rivals"])

    monkeypatch.setattr(paypal_docs.delivery, "deliver", deliver)
    app._dl_dir = tmp_path
    out_path = app.paths.folder_for(doc.category) / "Statement.pdf"
    assert app._take_business(tab, doc, site.business_ref(doc.href), out_path) is None
    assert not out_path.exists()
    assert app.progress.get(doc.key)["state"] == paypal_docs.State.NEEDS_MANUAL_REVIEW.value
    if outcome == "destroy":
        assert app.stats["wrong_document"] == 1
        assert not list(app.paths.manual_review.glob("*.pdf"))
    else:
        review, = app.paths.manual_review.glob("*.pdf")
        assert review.read_bytes() == pdf


@pytest.mark.parametrize("old_list,shown,printed", [
    (False, "", ""),
    (True, "", " Bis 20:29"),
    (False, "", " Bis 21:29"),
    (False, " Bis 21:29", " Bis 21:29"),
], ids=["date only beside timed", "cached before upgrade", "time in PDF", "time in table and PDF"])
def test_resume_finishes_a_report_discovered_without_a_cutoff(
        tmp_path, monkeypatch, old_list, shown, printed):
    dates = "01.08.31-31.08.31"
    timed = dict(READY, id="r2", duration=f"{dates} Bis 20:29")
    timed_control, date_control = _El("Herunterladen"), _El("Herunterladen")
    for control in (timed_control, date_control):
        monkeypatch.setattr(control, "click", lambda timeout=None, click=control.click: click())
    tab = _Table([timed_control])
    tab.rows = [f"{dates} Bis 20:29 PDF Herunterladen"]
    table_rows = [_Row([timed_control]), _Row([date_control])]
    monkeypatch.setattr(tab, "nth", lambda i: table_rows[i])
    if not old_list:
        tab.rows.append(f"{dates}{shown} PDF Herunterladen")
    listed = (timed,) if old_list else (READY, timed)
    view = _view(*listed, page=tab)
    app = _app(tmp_path, monkeypatch, site.listing_of(_view(READY) if old_list else view))
    app.cmd_discover()
    doc = app._select()[0]
    app.args.max_docs = 1
    app.config["refuse_wrong_documents"] = True
    app._dl_dir = tmp_path
    monkeypatch.setattr(app, "_read_statements", lambda page: pytest.fail("ran discovery"))
    monkeypatch.setattr(app, "_on_its_site", lambda: tab)
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app, "_business_view", lambda page: view)
    monkeypatch.setattr(site, "show_report_page", lambda page, view, target: True)
    monkeypatch.setattr(site, "_table_drawn", lambda page: True)
    monkeypatch.setattr(site, "_drawn_rows", lambda page: page.rows)
    monkeypatch.setattr(site.blob_capture, "arm", lambda page: None)
    period = "Zeitraum 01.08.2031 bis 31.08.2031" + printed
    pdf = text_pdf(["PayPal", period])

    def deliver(page, request, path, **kwargs):
        request.trigger()
        return paypal_docs.delivery.place(pdf, path, expect=request.expect, rivals=kwargs["rivals"])

    monkeypatch.setattr(paypal_docs.delivery, "deliver", deliver)
    app.cmd_resume()

    assert (timed_control.clicked, date_control.clicked) == ((1, 0) if old_list else (0, 1))
    assert app.progress.get(doc.key)["state"] == paypal_docs.State.COMPLETED.value
    saved, = app.paths.folder_for(doc.category).glob("*.pdf")
    assert saved.read_bytes() == pdf


def test_resume_never_substitutes_a_ready_report_for_an_expired_one(tmp_path, monkeypatch):
    tab = _PagingTable(_El("Herunterladen"))
    timed = dict(READY, id="r2", duration="01.08.31-31.08.31 Bis 21:29")
    tab.rows = [timed["duration"] + " PDF Herunterladen"]
    app = _app(tmp_path, monkeypatch, site.listing_of(_view(READY)))
    app.cmd_discover()
    cached, = app._select()
    app._reports = _view(dict(READY, reportStatus="Expired"), timed, page=tab)
    app._dl_dir = tmp_path
    monkeypatch.setattr(app, "_on_its_site", lambda: tab)
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(site, "_table_drawn", lambda page: True)
    monkeypatch.setattr(paypal_docs.delivery, "deliver",
                        lambda *a, **kw: pytest.fail("asked for another report"))

    app.cmd_resume()

    assert site.NOT_LISTED in app.progress.get(cached.key)["notes"]
    assert not app._already_done(cached)


def test_an_expired_report_can_be_the_one_already_saved(tmp_path, monkeypatch):
    timed = dict(READY, id="r2", duration="01.08.31-31.08.31 Bis 21:29")
    expired = dict(READY, reportStatus="Expired", duration="01.08.31-31.08.31 Bis 20:29")
    view = _view(timed, more=True)
    view.take([(200, [{"reports": [expired], "hasMore": False}])])
    app = _app(tmp_path, monkeypatch, site.listing_of(view))
    legacy, = site.listing_of(_view(READY))
    app._record_rawdoc(legacy, site.REPORTS_PAGE)
    old, = app._select()
    old.downloaded_ok = True
    app._record(old, paypal_docs.State.COMPLETED)
    asked = []
    monkeypatch.setattr(app, "_on_its_site", lambda: _AtReports())
    monkeypatch.setattr(app, "download_one", lambda page, doc, filename: asked.append(doc.href))
    app.args.yes = True
    app.cmd_run("all")

    assert asked == [site.period_of(timed).href()]
    app.progress.load()
    assert app._already_done(old)


def test_a_failed_attempt_does_not_take_the_place_of_a_saved_report(tmp_path, monkeypatch):
    first = dict(READY, duration="01.08.31-31.08.31 Bis 20:29")
    second = dict(READY, id="r2", duration="01.08.31-31.08.31 Bis 21:29")
    app = _app(tmp_path, monkeypatch, site.listing_of(_view(first, second)))
    legacy, = site.listing_of(_view(READY))
    app._record_rawdoc(legacy, site.REPORTS_PAGE)
    old, = app._select()
    old.downloaded_ok = True
    app._record(old, paypal_docs.State.COMPLETED)
    app.cmd_discover()
    target = next(doc for doc in app._select() if doc.href == site.period_of(first).href())
    assert not app._already_done(target)
    app._record(target, paypal_docs.State.FAILED)

    monkeypatch.setattr(app, "_read_statements", lambda page: site.listing_of(_view(first)))
    app.cmd_discover()
    app.progress.load()
    assert app._already_done(target)
    assert app.progress.get(target.key)["downloaded_ok"]
    assert app.progress.get(old.key) is None


@pytest.mark.parametrize("keep_pdf", [False, True], ids=["deleted PDF", "PDF with dates only"])
def test_rediscovery_keeps_saved_progress_when_only_one_report_covers_the_days(
        tmp_path, monkeypatch, keep_pdf):
    timed = dict(READY, duration="01.08.31-31.08.31 Bis 20:29")
    app = _app(tmp_path, monkeypatch, site.listing_of(_view(timed)))
    legacy, = site.listing_of(_view(READY))
    app._record_rawdoc(legacy, site.REPORTS_PAGE)
    old, = app._select()
    saved = app.paths.folder_for(old.category) / "Saved statement.pdf"
    pdf = text_pdf(["PayPal", "Zeitraum 01.08.2031 bis 31.08.2031"])
    saved.write_bytes(pdf)
    old.pdf_path, old.pdf_filename = str(saved), saved.name
    old.downloaded_ok = True
    app._record(old, paypal_docs.State.COMPLETED)
    if not keep_pdf:
        saved.unlink()

    app.args.yes = True
    monkeypatch.setattr(app, "_on_its_site", lambda: pytest.fail("reached downloads"))
    app.cmd_run("all")

    carried, = app._select()
    assert carried.href == site.period_of(timed).href()
    assert app.progress.get(old.key) is None
    app.progress.load()
    assert app.progress.get(carried.key)["pdf_path"] == str(saved)
    assert app._already_done(carried)
    if keep_pdf:
        assert saved.read_bytes() == pdf
    else:
        assert not saved.exists()


@pytest.mark.parametrize("date_only_listed", [False, True])
def test_rediscovery_carries_forward_the_saved_report_identified_by_its_printed_cutoff(
        tmp_path, monkeypatch, date_only_listed):
    dates = "01.08.31-31.08.31"
    first = dict(READY, id="r2", duration=f"{dates} Bis 20:29")
    second = dict(READY, id="r3", duration=f"{dates} Bis 21:29")
    view = _view(first, second, *([READY] if date_only_listed else []))
    app = _app(tmp_path, monkeypatch, site.listing_of(view))
    legacy, = site.listing_of(_view(READY))
    app._record_rawdoc(legacy, site.REPORTS_PAGE)
    old, = app._select()
    saved = app.paths.folder_for(old.category) / "Saved statement.pdf"
    pdf = text_pdf(["PayPal", "Zeitraum 01.08.2031 bis 31.08.2031 Bis 20:29"])
    saved.write_bytes(pdf)
    old.pdf_path, old.pdf_filename = str(saved), saved.name
    old.downloaded_ok = True
    app._record(old, paypal_docs.State.COMPLETED)

    asked = []
    monkeypatch.setattr(app, "_on_its_site", lambda: _AtReports())
    monkeypatch.setattr(app, "download_one", lambda page, doc, filename: asked.append(doc.href))
    app.args.yes = True
    app.cmd_run("all")

    assert asked == ([old.href] if date_only_listed else []) + [site.period_of(second).href()]
    carried = next(doc for doc in app._select() if doc.href == site.period_of(first).href())
    assert app.progress.get(carried.key)["pdf_path"] == str(saved)
    assert app.progress.get(old.key) is None
    assert saved.read_bytes() == pdf
    saved.unlink()
    app.progress.load()
    assert app._already_done(carried)


def test_structured_durations_with_different_cutoffs_make_separate_discovery_records():
    times = ["20:29", "21:29"]
    rows = [dict(READY, id=f"r{i}", duration={"startDate": "01.08.31",
                                             "endDate": f"31.08.31 Bis {end}"})
            for i, end in enumerate(times)]
    listing = site.listing_of(_view(*rows))
    assert [site.business_ref(doc.href).end_time for doc in listing] == times
    assert not listing.unread


@pytest.mark.parametrize("press,asked", [
    ({"tag": "button", "type": "button", "inForm": False}, True),
    ({"tag": "button", "type": None, "inForm": True}, False),        # a form's Download submits
    ({"tag": "button", "type": "invalid", "inForm": True}, False),
    ({"tag": "button", "type": "button", "formAttr": True}, False),  # backed by a form elsewhere
    ({"tag": "a", "type": None, "href": "https://outside.example/get"}, False),
])
def test_a_row_download_is_pressed_only_when_it_would_not_submit_a_form(
        monkeypatch, press, asked):
    monkeypatch.setattr(site, "_table_drawn", lambda page, wait_ms=0: True)
    monkeypatch.setattr(site, "_drawn_rows", lambda page: ["Aug 1, 2031 - Aug 31, 2031 Download"])
    el = _El("Download", **press)
    page = _Table([el])
    page.url = "https://www.paypal.com/reports/accountStatements"
    ref = site.Period(start="2031-08-01", end="2031-08-31")
    request, why = site.statement_request(page, ref, _view(READY, page=page))
    assert (request is not None) is asked, why


# -- paging, the press-time recheck and the logs ------------------------------

def test_an_unreadable_answer_during_paging_means_not_whole_whatever_a_later_one_says():
    view = site.Reports(None)
    view.take([(200, [{"reports": [READY], "hasMore": True}])])
    view.take([(500, None)])
    view.take([(200, [{"reports": [PENDING], "hasMore": False}])])
    assert view.more is False and view.unread == 1 and not view.whole
    assert not site.listing_of(view).whole


def test_a_load_that_is_not_listed_at_all_is_why_it_is_not_listed_never_cut_short(
        tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, [])
    sentinel = site.SessionExpired("PayPal showed a sign-in page")
    monkeypatch.setattr(site, "why_unlisted", lambda page, view, landed="": sentinel)
    with pytest.raises(site.SessionExpired) as got:
        app._whole_reports(_Footer(), site.Reports(None))
    assert got.value is sentinel and not isinstance(got.value, site.ReportsCutShort)


def test_a_target_beyond_the_pages_that_cannot_be_paged_to_stops_the_run_not_manual_review(
        tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, [])
    view = _view(PENDING, more=True)
    monkeypatch.setattr(paypal_docs.App, "_business_view", lambda self, page: view)
    monkeypatch.setattr(site, "more_reports", lambda page, v: False)
    ref = site.Period(start="2031-08-01", end="2031-08-31")
    doc = paypal_docs.Document(category="Statement", date="2031-08-31",
                               title="Monthly Statement - August 2031", summary="Monthly Statement",
                               href=ref.href(), confidence=1.0, row_index=0)
    with pytest.raises(site.ReportsCutShort):
        app._take_business(_Footer(), doc, ref, tmp_path / "s.pdf")
    assert app.stats["manual_review"] == 0


@pytest.mark.parametrize("change", [
    {"inForm": True, "type": None},                    # now submits a form
    {"tag": "a", "href": "https://outside.example/"},   # now leaves PayPal
])
def test_a_control_that_changes_between_the_choice_and_the_press_is_not_pressed(
        monkeypatch, change):
    monkeypatch.setattr(site, "_table_drawn", lambda page, wait_ms=0: True)
    monkeypatch.setattr(site, "_drawn_rows", lambda page: ["Aug 1, 2031 - Aug 31, 2031 Download"])
    monkeypatch.setattr(site.blob_capture, "arm", lambda page: True)
    el = _El("Download", tag="button", type="button")
    page = _Table([el])
    page.url = "https://www.paypal.com/reports/accountStatements"
    request, why = site.statement_request(page, site.Period(start="2031-08-01", end="2031-08-31"),
                                          _view(READY, page=page))
    assert request is not None, why
    el.press.update(change)
    with pytest.raises(RuntimeError):
        request.trigger()
    assert el.clicked == 0


@pytest.mark.parametrize("reload", [False, True], ids=["same load", "same URL reload"])
def test_a_control_that_still_reads_the_same_is_pressed_only_on_its_load(monkeypatch, reload):
    monkeypatch.setattr(site, "_table_drawn", lambda page, wait_ms=0: True)
    monkeypatch.setattr(site, "_drawn_rows", lambda page: ["Aug 1, 2031 - Aug 31, 2031 Download"])
    monkeypatch.setattr(site.blob_capture, "arm", lambda page: True)
    el = _El("Download", tag="button", type="button")
    el.click = lambda timeout=None: setattr(el, "clicked", el.clicked + 1)
    page = _Table([el])
    page.url = "https://www.paypal.com/reports/accountStatements"
    request, _ = site.statement_request(page, site.Period(start="2031-08-01", end="2031-08-31"),
                                        _view(READY, page=page))
    if reload:
        page.load += 1
        with pytest.raises(site.ReportsCutShort):
            request.trigger()
        assert el.clicked == 0
    else:
        request.trigger()
        assert el.clicked == 1


def test_an_icon_inside_a_next_control_need_not_say_next_but_may_not_be_forbidden():
    shows = {"shows": "Next", "named": ["chevron right"]}
    assert site.is_next_page_control(["Next"], shows)
    assert not site.is_next_page_control(["Next"], {"shows": "Next", "named": ["Submit request"]})
    assert not site.is_next_page_control(["Next", "Submit request"], shows)
    assert not site.is_next_page_control(["Next"], {"shows": "Previous", "named": []})
    assert not site.is_next_page_control([], {"shows": "", "named": ["Next"]})


class _GotoFails:
    url = "https://www.paypal.com/myaccount/summary"

    def goto(self, *a, **k):
        raise OSError(13, "denied", "/home/Zorvexquill/secret")

    def wait_for_timeout(self, _ms): pass
    def on(self, *a): pass
    def remove_listener(self, *a): pass


@pytest.mark.parametrize("call", [
    lambda page: site.goto_documents(page, fresh=True),
    lambda page: site.open_reports(page, wait_ms=0),
])
def test_a_page_that_will_not_load_is_logged_by_the_type_of_its_error_only(caplog, call):
    with caplog.at_level("INFO"):
        call(_GotoFails())
    assert "PermissionError" in caplog.text
    assert "Zorvexquill" not in caplog.text and "denied" not in caplog.text


def test_a_load_that_also_got_an_unreadable_answer_is_not_verified(
        tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch, [])
    view = _view(READY)
    view.take([(500, None)])
    with pytest.raises(site.ReportsCutShort):
        app._whole_reports(_Footer(), view)
    assert not view.verified


@pytest.mark.parametrize("earlier_failure", [False, True], ids=["first failure", "earlier failure"])
def test_the_download_recheck_stops_for_running_reports_and_says_what_the_failure_file_holds(
        tmp_path, monkeypatch, capsys, earlier_failure):
    first = dict(READY, createdOn="2031-08-30T20:10:00Z")
    second = dict(first, id="r2", createdOn="2031-08-31T20:10:00Z")
    app = _app(tmp_path, monkeypatch, site.listing_of(_view(first)))
    app.args.yes = True
    monkeypatch.setattr(app, "_on_its_site", _AtReports)
    monkeypatch.setattr(app, "check_session", lambda page: None)
    monkeypatch.setattr(app, "_business_view", lambda page: _view(first, more=True))
    monkeypatch.setattr(site, "more_reports", lambda page, view: view.take(
        [(200, [{"reports": [second], "hasMore": False}])]) > 0)
    monkeypatch.setattr(site, "statement_request", lambda *_a, **_k: pytest.fail("reached downloads"))
    if earlier_failure:
        app.write_failure("find the statement row", site.NO_CONTROL, command="all")

    with pytest.raises(paypal_docs.listing.ListNotRead):
        app.cmd_run("all")

    said = " ".join(capsys.readouterr().out.split())
    assert "Save each of them manually" in said
    promised = "the file this run writes says what kind of value it was" in said.lower()
    assert promised == (not earlier_failure)
    failure = _file(tmp_path, "failure-all-*.json")
    if earlier_failure:
        assert failure["reason"] == site.NO_CONTROL
    else:
        facts = failure["extra"]["postmortem"]
        assert facts["unread_same_period"] == 1
        assert facts["unread"] == [{"reads_as": "unread same period",
                                   "status": "ready", "type": "pdf", "period": "named"}]


def test_a_span_inside_a_submit_button_in_a_row_is_never_the_download_pressed(monkeypatch):
    monkeypatch.setattr(site, "_table_drawn", lambda page, wait_ms=0: True)
    monkeypatch.setattr(site, "_drawn_rows", lambda page: ["Aug 1, 2031 - Aug 31, 2031 Download"])
    el = _El("Download", tag="span", type=None,
             enclosing={"tag": "button", "type": "submit", "inForm": True, "formAttr": False})
    page = _Table([el])
    page.url = "https://www.paypal.com/reports/accountStatements"
    request, _ = site.statement_request(page, site.Period(start="2031-08-01", end="2031-08-31"),
                                        _view(READY, page=page))
    assert request is None


@pytest.mark.parametrize("body", [
    {"data": {"error": "unavailable"}},
    {"data": {"statements": None}},
    {"data": {"statements": "none"}},
])
def test_data_with_no_list_of_years_is_unread_never_an_empty_list(reports, body):
    with pytest.raises(site.ListUnread):
        site.collect_download_docs(_Page(_answer(body=body)))
    assert reports.asked == 0


# -- an absent list beside PayPal's own error page ----------------------------
#
# A tester's personal account answered its monthly list with a 403 in HTML
# and showed PayPal's error page at the statements address, and 0.76.0
# stopped on that page without trying the reports page where the account
# keeps its statements (#284). The reports page now decides, and only the
# statements it holds outweigh the error page.

ERROR_AT = "/myaccount/statements/monthly"


@pytest.fixture()
def error_page(monkeypatch):
    monkeypatch.setattr(site, "error_page", lambda page: ERROR_AT)


@pytest.mark.parametrize("answer", [_html(403), _answer(404)])
def test_an_absent_list_on_the_error_page_reads_the_statements_on_the_reports_page(
        reports, error_page, answer):
    docs = site.collect_download_docs(_Page(answer))
    assert isinstance(docs, site.Listing) and docs.on_request
    assert [d.title for d in docs] == ["Monthly Statement - August 2031"]
    assert reports.asked == 1


@pytest.mark.parametrize("read", [
    site.listing_of(_view()),                     # nothing there
    site.listing_of(_view(PENDING, CSV)),         # rows, none a statement ready to take
    site.ReportsUnread("/reports/accountStatements"),
    site.SentElsewhere("/smarthelp/home"),
    site.SessionExpired("the PayPal business statements page did not open"),
    site.PlaywrightError("closed"),
])
def test_an_absent_list_on_the_error_page_with_no_statements_found_still_stops_on_the_page(
        reports, error_page, read):
    reports.read = read
    with pytest.raises(site.PageUnavailable) as got:
        site.collect_download_docs(_Page(_html(403)))
    assert got.value.where == ERROR_AT and reports.asked == 1


@pytest.mark.parametrize("answer", [
    _answer(503),                                 # refused, not absent
    _answer(200, {"sys": {}}),                    # another page
    _answer(body={"data": {"statements": [{"year": "2031", "details": "x"}]}}),  # unread
])
def test_a_list_refused_otherwise_on_the_error_page_stops_without_the_reports_page(
        reports, error_page, answer):
    with pytest.raises(site.PageUnavailable):
        site.collect_download_docs(_Page(answer))
    assert reports.asked == 0


@pytest.mark.parametrize("answer", [_html(401), _html(403, "https://www.paypal.com/signin?x=1")])
def test_a_sign_out_on_the_error_page_is_still_a_sign_out(reports, error_page, answer):
    with pytest.raises(site.SessionExpired) as got:
        site.collect_download_docs(_Page(answer))
    assert not isinstance(got.value, site.PageUnavailable) and reports.asked == 0


def test_an_absent_list_with_no_error_page_reads_the_reports_page_as_before(reports, monkeypatch):
    monkeypatch.setattr(site, "error_page", lambda page: "")
    reports.read = site.listing_of(_view())
    docs = site.collect_download_docs(_Page(_html(403)))
    assert docs.on_request and list(docs) == [] and reports.asked == 1


def test_a_monthly_list_that_comes_beside_the_words_is_read_and_the_reports_page_never_opened(
        reports, error_page):
    docs = site.collect_download_docs(_Page(_answer(body=MONTHLY)))
    assert [d.title for d in docs] == ["Monthly Statement - February 2031"]
    assert reports.asked == 0


def _run_on(tmp_path, monkeypatch, *flags):
    cfg = json.loads((APP_DIR / "config.example.json").read_text(encoding="utf-8"))
    cfg.update({"owner": "Tester", "output_dir": str(tmp_path / "out"),
                "delay_min_seconds": 0, "delay_max_seconds": 0})
    path = tmp_path / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    page = _Page(_html(403))
    monkeypatch.setattr(paypal_docs.App, "page", lambda self: page)
    monkeypatch.setattr(site, "goto_documents", lambda page, fresh=False: True)
    app = paypal_docs.App(paypal_docs.build_parser().parse_args(
        list(flags) + ["--config", str(path)]))
    app.stats["mode"] = flags[0].lstrip("-")
    return app


def test_discover_on_the_error_page_records_what_the_reports_page_holds(
        reports, error_page, tmp_path, monkeypatch, capsys):
    app = _run_on(tmp_path, monkeypatch, "--discover")
    app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "did not load" not in said and "makes these statements on request" in said
    [rec] = app.discovery.data.values()
    assert site.business_ref(rec["href"]) is not None
    assert not list((tmp_path / "out").rglob("failure*"))


def test_discover_on_the_error_page_with_an_empty_reports_page_stops_with_a_file(
        reports, error_page, tmp_path, monkeypatch, capsys):
    reports.read = site.listing_of(_view())
    app = _run_on(tmp_path, monkeypatch, "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "PayPal's statements page did not load" in said and "not a failure" not in said
    assert app.discovery.data == {}
    assert len(list((tmp_path / "out").rglob("failure-discover-*.json"))) == 1


def test_login_on_the_error_page_is_a_success_when_the_reports_page_holds_statements(
        reports, error_page, tmp_path, monkeypatch, capsys):
    app = _run_on(tmp_path, monkeypatch, "--login")
    app.cmd_login()
    said = " ".join(capsys.readouterr().out.split())
    assert "Success" in said and "did not load" not in said
    assert reports.asked == 1


def test_login_on_the_error_page_with_an_empty_reports_page_still_says_it_did_not_load(
        reports, error_page, tmp_path, monkeypatch, capsys):
    reports.read = site.listing_of(_view())
    app = _run_on(tmp_path, monkeypatch, "--login")
    app.cmd_login()
    said = " ".join(capsys.readouterr().out.split())
    assert "Success" not in said and "PayPal's statements page did not load" in said
    assert len(list((tmp_path / "out").rglob("failure-login-*.json"))) == 1


# -- a reports page behind the error page that gave nothing to take (#284) -----

def _file(tmp_path, stem):
    [path] = list((tmp_path / "out").rglob(stem))
    return json.loads(path.read_text(encoding="utf-8"))


def test_an_empty_read_behind_the_error_page_carries_its_counts_and_never_a_word_of_the_page(
        reports, error_page):
    reports.read = site.listing_of(_view(PENDING, CSV))
    with pytest.raises(site.PageUnavailable) as got:
        site.collect_download_docs(_Page(_html(403)))
    assert got.value.facts == {
        "reports_page": "read", "rows": 2, "whole": True, "ready": 0,
        "not_ready": 1, "other_type": 1, "unread_type": 0, "unread_status": 0,
        "unread_period": 0, "unread_same_day": 0, "has_more": False}


@pytest.mark.parametrize("read, kind", [
    (site.ReportsUnread("/reports/accountStatements", seen=3), "list could not be read"),
    (site.SentElsewhere("/smarthelp/home"), "sent elsewhere"),
    (site.SessionExpired("the PayPal business statements page did not open"), "did not open"),
    ])
def test_why_the_reports_page_gave_nothing_is_kept_beside_the_error_page(
        reports, error_page, read, kind):
    reports.read = read
    with pytest.raises(site.PageUnavailable) as got:
        site.collect_download_docs(_Page(_html(403)))
    assert got.value.facts["reports_page"] == kind


def test_reports_none_of_which_this_app_can_read_are_not_put_down_to_the_error_page(
        reports, error_page):
    odd = dict(READY, reportStatus="Zorvexquill")
    reports.read = site.listing_of(_view(odd))
    docs = site.collect_download_docs(_Page(_html(403)))
    assert list(docs) == [] and len(docs.unread) == 1 and docs.on_request
    assert docs.counts[site.UNREAD_STATUS] == 1


def test_discover_with_reports_none_of_which_can_be_read_stops_on_them_and_says_what_kind(
        reports, error_page, tmp_path, monkeypatch, capsys):
    odd = dict(READY, reportStatus="Zorvexquill")
    reports.read = site.listing_of(_view(odd))
    app = _run_on(tmp_path, monkeypatch, "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "did not load" not in said and "could not read" in said
    assert app.discovery.data == {}
    body = _file(tmp_path, "failure-discover-*.json")
    assert body["reason"] == "a row could not be read"
    assert "zorvex" not in json.dumps(body).lower()


def test_discover_with_an_empty_reports_page_writes_the_counts(
        reports, error_page, tmp_path, monkeypatch, capsys):
    reports.read = site.listing_of(_view(PENDING, CSV))
    app = _run_on(tmp_path, monkeypatch, "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "which held 2 report(s)" in said and "none was a ready PDF statement" in said
    body = _file(tmp_path, "failure-discover-*.json")
    assert body["reason"] == "paypal showed its own error page"
    facts = body["extra"]["postmortem"]
    assert facts["reports_page"] == "read" and facts["rows"] == 2
    assert facts["not_ready"] == 1 and facts["other_type"] == 1 and facts["ready"] == 0


def test_discover_with_a_reports_page_that_gave_no_list_says_so_in_the_file(
        reports, error_page, tmp_path, monkeypatch, capsys):
    reports.read = site.ReportsUnread("/reports/accountStatements", seen=2)
    app = _run_on(tmp_path, monkeypatch, "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "gave no list of statements" in said
    facts = _file(tmp_path, "failure-discover-*.json")["extra"]["postmortem"]
    assert facts["reports_page"] == "list could not be read" and facts["answers_seen"] == 2


# -- review of the first fix: Login, Diagnose, selectors, the console (#284) ---

ODD = dict(READY, reportStatus="Zorvexquill")


def _selectors_emitted(monkeypatch):
    sent = {}

    def record(*a, **k):
        sent["selectors"] = k.get("selectors")
        sent["extra"] = k.get("extra")
        return None
    monkeypatch.setattr(paypal_docs.failure, "write_failure", record)
    return sent


@pytest.mark.parametrize("rows", [(ODD,), (PENDING, CSV), (PENDING, ODD)])
def test_login_never_succeeds_on_reports_none_of_which_it_can_take(
        reports, error_page, tmp_path, monkeypatch, capsys, rows):
    reports.read = site.listing_of(_view(*rows))
    sent = _selectors_emitted(monkeypatch)
    app = _run_on(tmp_path, monkeypatch, "--login")
    app.cmd_login()
    said = " ".join(capsys.readouterr().out.split())
    assert "Success" not in said and "paperpull paypal pilot" not in said
    assert "PayPal's statements page did not load" in said
    facts = sent["extra"]["postmortem"]
    assert facts["reports_page"] == "read" and facts["rows"] == len(rows)
    assert "zorvex" not in json.dumps(facts).lower()


def test_diagnose_counts_reports_it_could_not_read_and_none_of_their_words(
        tmp_path, monkeypatch):
    monkeypatch.setattr(site, "business_statements",
                        lambda page, landed="", page_forward=True:
                        site.listing_of(_view(ODD, PENDING, CSV)))
    app = _app(tmp_path, monkeypatch, None)
    monkeypatch.setattr(paypal_docs.App, "page", lambda self: _DiagPage())
    monkeypatch.setattr(site, "goto_documents", lambda page, fresh=False: True)
    monkeypatch.setattr(site, "survey", lambda page: ({}, None))
    monkeypatch.setattr(site, "_listed", lambda page: [])
    monkeypatch.setattr(site, "expand_all", lambda page: None)
    monkeypatch.setattr(site, "scroll_full_page", lambda page: None)
    app.cmd_diagnose()
    text = next((tmp_path / "out").rglob("diagnose-documents.json")).read_text("utf-8")
    counts = json.loads(text)["reports_counts"]
    assert counts["ready"] == 0 and counts["unread_status"] == 1
    assert counts["not_ready"] == 1 and counts["other_type"] == 1
    assert "zorvex" not in text.lower()


@pytest.mark.parametrize("on_reports, want", [
    (True, site.BUSINESS_FALLBACK), (False, site.FALLBACK)])
def test_discover_counts_the_selectors_of_the_page_the_tab_rests_on(
        reports, error_page, tmp_path, monkeypatch, on_reports, want):
    reports.read = site.listing_of(_view(PENDING))
    monkeypatch.setattr(site, "on_reports", lambda page: on_reports)
    sent = _selectors_emitted(monkeypatch)
    app = _run_on(tmp_path, monkeypatch, "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert sent["selectors"] == want


@pytest.mark.parametrize("on_reports, want", [
    (True, site.BUSINESS_FALLBACK), (False, site.FALLBACK)])
def test_login_counts_the_selectors_of_the_page_the_tab_rests_on(
        reports, error_page, tmp_path, monkeypatch, on_reports, want):
    reports.read = site.listing_of(_view(PENDING))
    monkeypatch.setattr(site, "on_reports", lambda page: on_reports)
    sent = _selectors_emitted(monkeypatch)
    app = _run_on(tmp_path, monkeypatch, "--login")
    app.cmd_login()
    assert sent["selectors"] == want


def test_a_list_that_is_not_whole_is_said_to_be_only_the_first_part(
        reports, error_page, tmp_path, monkeypatch, capsys):
    reports.read = site.listing_of(_view(PENDING, more=True))
    app = _run_on(tmp_path, monkeypatch, "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "only the first part" in said and "said more follow" in said


# -- review of the second fix: counts, hasMore and a browser error (#284) -----

def test_a_list_that_does_not_say_whether_more_follow_is_only_said_to_be_possibly_incomplete(
        reports, error_page, tmp_path, monkeypatch, capsys):
    view = site.Reports(None)
    view.take([(200, [{"reports": [PENDING]}])])          # no hasMore at all
    reports.read = site.listing_of(view)
    app = _run_on(tmp_path, monkeypatch, "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "may be incomplete" in said and "more follow" not in said


def test_a_mixed_list_keeps_every_count_in_the_discover_failure_file(
        tmp_path, monkeypatch, capsys):
    found = site.listing_of(_view(PENDING, CSV, ODD))
    found.on_request = True
    sent = _selectors_emitted(monkeypatch)
    app = _app(tmp_path, monkeypatch, found)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    facts = sent["extra"]["postmortem"]
    assert (facts["rows"], facts["not_ready"], facts["other_type"],
            facts["unread_status"]) == (3, 1, 1, 1)
    assert len(facts["unread"]) == 1 and "zorvex" not in json.dumps(facts).lower()


def _diag(tmp_path, monkeypatch, read, asked=None, shown=lambda page: ERROR_AT):
    def business(page, landed="", page_forward=True):
        if isinstance(read, Exception):
            raise read
        return read
    monkeypatch.setattr(site, "business_statements", business)
    monkeypatch.setattr(site, "error_page", shown)
    app = _app(tmp_path, monkeypatch, None)
    monkeypatch.setattr(paypal_docs.App, "page", lambda self: _DiagPage())
    monkeypatch.setattr(site, "goto_documents", lambda page, fresh=False: True)
    monkeypatch.setattr(site, "survey", lambda page: ({}, None))

    def absent(page):
        if asked is not None:
            asked.append("list")
        raise site.ListAbsent("none")
    monkeypatch.setattr(site, "_listed", absent)
    monkeypatch.setattr(site, "expand_all", lambda page: None)
    monkeypatch.setattr(site, "scroll_full_page", lambda page: None)
    app.cmd_diagnose()
    return json.loads(next((tmp_path / "out").rglob("diagnose-documents.json")).read_text("utf-8"))


def test_diagnose_through_the_error_page_fallback_keeps_what_the_reports_page_held(
        tmp_path, monkeypatch):
    out = _diag(tmp_path, monkeypatch, site.listing_of(_view(PENDING, CSV)))
    facts = out["error_page_reports"]
    assert facts["reports_page"] == "read" and facts["rows"] == 2
    assert facts["not_ready"] == 1 and facts["other_type"] == 1
    assert "error" not in out


def test_diagnose_says_more_follow_only_when_paypal_said_so(tmp_path, monkeypatch):
    view = site.Reports(None)
    view.take([(200, [{"reports": [READY]}])])             # hasMore missing
    listing = site.listing_of(view)
    listing.on_request = True
    out = _diag(tmp_path, monkeypatch, listing)
    assert out["reports_more_follow"] is False and out["reports_incomplete"] is True
    listing = site.listing_of(_view(READY, more=True))
    listing.on_request = True
    (tmp_path / "again").mkdir()
    out = _diag(tmp_path / "again", monkeypatch, listing)
    assert out["reports_more_follow"] is True


def test_a_browser_error_reading_the_reports_page_is_kept_as_one(monkeypatch):
    def boom(page, landed="", page_forward=True):
        raise site.PlaywrightError("closed")
    monkeypatch.setattr(site, "business_statements", boom)
    with pytest.raises(site.PageUnavailable) as got:
        site.reports_behind_error_page(_Page(_html(403)), ERROR_AT, site.ListAbsent("x"))
    assert got.value.facts["reports_page"] == "browser error"


# -- review of the third fix: no second request, labels, wording (#284) --------

def test_diagnose_after_the_error_page_asks_for_nothing_more_and_notes_the_page(
        tmp_path, monkeypatch):
    asked = []
    shown = iter([False, True])          # the error page appears only after the reload
    read = site.listing_of(_view(PENDING))
    monkeypatch.setattr(site, "business_statements",
                        lambda page, landed="", page_forward=True: read)
    app = _app(tmp_path, monkeypatch, None)
    monkeypatch.setattr(paypal_docs.App, "page", lambda self: _DiagPage())
    monkeypatch.setattr(site, "goto_documents", lambda page, fresh=False: True)
    monkeypatch.setattr(site, "error_page",
                        lambda page: ERROR_AT if next(shown, True) else "")
    monkeypatch.setattr(site, "survey", lambda page: ({}, None))
    monkeypatch.setattr(site, "expand_all", lambda page: None)
    monkeypatch.setattr(site, "scroll_full_page", lambda page: None)

    def absent(page):
        asked.append("list")
        raise site.ListAbsent("none")
    monkeypatch.setattr(site, "_listed", absent)
    app.cmd_diagnose()
    out = json.loads(next((tmp_path / "out").rglob("diagnose-documents.json")).read_text("utf-8"))
    # One request once the page is being read. The survey before it, left out
    # here, reads the list for itself, as it always has.
    assert asked == ["list"]
    assert out["error_page"] is True and out["rows_collected"] == 0
    assert out["error_page_reports"]["reports_page"] == "read"


@pytest.mark.parametrize("read, label", [
    (site.ReportsUnread("/reports/accountStatements"), "list never arrived"),
    (site.ReportsUnread("/reports/accountStatements", seen=1), "list could not be read"),
    (site.SentElsewhere("/smarthelp/home"), "sent elsewhere"),
    (site.SessionExpired("x"), "did not open"),
    (site.PlaywrightError("closed"), "browser error"),
    (site.listing_of(_view(PENDING)), "read"),
])
def test_every_label_of_the_reports_page_survives_the_diagnose_file(
        tmp_path, monkeypatch, read, label):
    out = _diag(tmp_path, monkeypatch, read)
    assert out["error_page_reports"]["reports_page"] == label


class _StaysPut:
    """A tab whose load of the reports address times out and never moves."""
    url = "https://www.paypal.com/myaccount/statements/monthly"

    def goto(self, url, **_):
        raise site.PlaywrightError("Timeout")

    def wait_for_timeout(self, _ms):
        pass

    def on(self, *a):
        pass

    def remove_listener(self, *a):
        pass


def test_a_reports_load_that_times_out_with_the_tab_unmoved_is_not_sent_elsewhere(
        monkeypatch):
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda page: "")
    monkeypatch.setattr(site, "REPORTS_WAIT_MS", 500, raising=False)
    monkeypatch.setattr(site, "REPORTS_SETTLE_MS", 100, raising=False)
    with pytest.raises(site.PageUnavailable) as got:
        site.reports_behind_error_page(_StaysPut(), ERROR_AT, site.ListAbsent("x"))
    assert got.value.facts["reports_page"] == "did not open"


def test_a_reports_load_that_moved_the_tab_elsewhere_is_still_sent_elsewhere(monkeypatch):
    tab = _StaysPut()

    def moved(url, **_):
        tab.url = "https://www.paypal.com/smarthelp/home"
        raise site.PlaywrightError("Timeout")
    tab.goto = moved
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda page: "")
    monkeypatch.setattr(site, "REPORTS_WAIT_MS", 500, raising=False)
    monkeypatch.setattr(site, "REPORTS_SETTLE_MS", 100, raising=False)
    with pytest.raises(site.PageUnavailable) as got:
        site.reports_behind_error_page(tab, ERROR_AT, site.ListAbsent("x"))
    assert got.value.facts["reports_page"] == "sent elsewhere"


def test_get_new_with_only_unreadable_reports_and_no_hasmore_does_not_claim_more_follow(
        tmp_path, monkeypatch, capsys):
    view = site.Reports(None)
    view.take([(200, [{"reports": [ODD]}])])               # no hasMore
    found = site.listing_of(view)
    found.on_request = True
    app = _app(tmp_path, monkeypatch, found)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "may be incomplete" in said and "said more of the list follows" not in said
    assert "more statements follow" not in said


def test_get_new_says_more_follow_when_paypal_said_so(tmp_path, monkeypatch, capsys):
    found = site.listing_of(_view(ODD, more=True))
    found.on_request = True
    app = _app(tmp_path, monkeypatch, found)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = " ".join(capsys.readouterr().out.split())
    assert "PayPal said more of the list follows" in said


def test_a_reports_load_that_times_out_during_a_download_leaves_the_record_alone(
        tmp_path, monkeypatch):
    """The unmoved tab is only a word in the failure file. Taking it for an
    ended session rewrote the document's record and told the person to sign
    in again (review of #284)."""
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda page: "")
    monkeypatch.setattr(site, "REPORTS_WAIT_MS", 500, raising=False)
    app = _app(tmp_path, monkeypatch, None)
    recorded = []
    monkeypatch.setattr(app, "_record", lambda *a, **k: recorded.append(a))
    monkeypatch.setattr(app, "_business_view", site.open_reports)
    with pytest.raises(site.SentElsewhere) as got:
        app._take_business(_StaysPut(), object(), object(), tmp_path / "s.pdf")
    assert got.value.stayed and recorded == []


@pytest.mark.parametrize("landed", ["chrome-error://chromewebdata/", "about:blank", site.BASE + "/signin"],
                         ids=["browser error page", "blank tab", "sign-in page"])
def test_a_failed_reports_load_is_reported_without_changing_the_statement_record(
        tmp_path, monkeypatch, capsys, landed):
    sign_in = landed.endswith("/signin")

    class FailedLoad(_StaysPut):
        url = "about:blank" if landed == "about:blank" else _StaysPut.url

        def goto(self, url, **kwargs):
            if sign_in:
                self.url = site.BASE + "/signin"
                return
            raise site.PlaywrightError("net::ERR_CONNECTION_REFUSED")

        def wait_for_timeout(self, ms):
            self.url = landed

    page = FailedLoad()
    app = _app_for_download(tmp_path, monkeypatch)
    raw, = site.listing_of(_view(READY))
    app._record_rawdoc(raw, site.REPORTS_PAGE)
    doc, = app._select()
    app._record(doc, paypal_docs.State.FAILED, notes="Earlier attempt")
    before = app.progress.get(doc.key).copy()
    discovery_before = app.discovery.get(doc.key).copy()
    monkeypatch.setattr(app, "_on_its_site", lambda: page)

    with pytest.raises(SystemExit):
        app.process([doc])

    said = capsys.readouterr().out
    if sign_in:
        assert "Sign in again" in said
    else:
        assert "business statements page did not load" in said
        assert "Sign in again" not in said
    assert app.progress.get(doc.key) == before
    assert app.discovery.get(doc.key) == discovery_before


def test_diagnose_after_unreadable_reports_asks_for_no_monthly_list_again(
        tmp_path, monkeypatch):
    asked = []
    listing = site.listing_of(_view(ODD))
    assert not listing and listing.unread
    listing.on_request = True
    out = _diag(tmp_path, monkeypatch, listing, asked)
    assert out["reports_page_used"] is True and out["rows_collected"] == 0
    assert asked == ["list"]


def test_diagnose_notes_the_error_page_when_the_reports_behind_it_could_not_be_read(
        tmp_path, monkeypatch):
    """The error page came only after the reload, and the reports page gave a
    list of which nothing could be read (review of #284)."""
    looks = iter([""])                   # nothing at the first look
    out = _diag(tmp_path, monkeypatch, site.listing_of(_view(ODD)),
                shown=lambda page: next(looks, ERROR_AT))
    assert out["error_page"] is True and out["reports_counts"]["unread_status"] == 1


def test_a_reports_load_that_moves_the_tab_late_is_sent_elsewhere(monkeypatch):
    tab = _StaysPut()

    def late(page, listening, wait_ms):
        tab.url = "https://www.paypal.com/smarthelp/home"
    monkeypatch.setattr(site, "_wait_for_list", late)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda page: "")
    with pytest.raises(site.PageUnavailable) as got:
        site.reports_behind_error_page(tab, ERROR_AT, site.ListAbsent("x"))
    assert got.value.facts["reports_page"] == "sent elsewhere"


@pytest.mark.parametrize("on_it", [True, False])
def test_an_unread_list_counts_the_selectors_of_the_page_the_tab_is_on(
        tmp_path, monkeypatch, on_it):
    found = site.listing_of(_view(ODD))
    found.on_request = True
    sent = _selectors_emitted(monkeypatch)
    app = _app(tmp_path, monkeypatch, found)
    monkeypatch.setattr(site, "on_reports", lambda page: on_it)
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert (sent["selectors"] == site.FALLBACK) is not on_it
