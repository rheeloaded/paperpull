"""The invoice archive and its PDFs, read from an invented site.

The site has the shape the recorded page's own requests have: the archive
asks one address for the invoices of a range of dates, and each invoice links
to its PDF, all on the Control-Center's own host. The two words the recording
hides, one in the path and the name of the range, are invented here, and the
app learns them from the page. A real browser asks for everything, so what
the page's script may reach is held here too. Every number and date is made up.
"""
import json
import re
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import oneandone_docs as app_mod
import oneandone_site as site
from paperpull_core import run_reporting

HOST = "control-center.1und1.de"
HOME = f"https://{HOST}/homepage.html"
SERVICE = "/service/word"
YEAR = date.today().year


def invoice(number, day, kind="SINGLE", **more):
    address = f"documents;type=invoice;id={number}.pdf;date={day}"
    return {"invoiceId": f"i{number}", "type": kind, "printDate": day, "gross": 29.99, "currency": "EUR",
            "customerId": 1, "links": {"self": {"href": "x", "path": "x"}, "invoice-document": {
                "href": f"https://{HOST}{SERVICE}/{address}", "path": f"/word/{address}"}}, **more}


def pdf(text):
    return b"%PDF-1.4\n%" + text.encode() + b"\n" + b"0" * 3000 + b"\n%%EOF"


def number(year, month):
    return f"{year}{month:02}000001"


class Site:
    """The invented site, and everything that was asked of it. The archive
    page asks for the two newest years, as the recorded one did."""

    def __init__(self):
        self.invoices = [invoice(number(YEAR - back, month), f"{YEAR - back}-{month:02}-05")
                         for back in (1, 2, 3, 4) for month in (3, 9)]
        self.asked = []
        self.answers = {}       # the start or end of a path to {status, body, headers}
        self.signed_out = False
        self.lists_asked = [(YEAR - 1, YEAR), (YEAR - 2, YEAR - 1)]
        self.accepts = set()

    def handle(self, route):
        request = route.request
        parts = urlsplit(request.url)
        path = parts.path
        self.asked.append((request.method, parts.hostname, path))
        for part, answer in self.answers.items():
            if path.startswith(SERVICE + part) or path.endswith(part):
                return route.fulfill(**answer)
        if self.signed_out:
            return route.fulfill(status=200, content_type="text/html", body="<input type=password>")
        between = re.fullmatch(SERVICE + r"/invoices;between=([\d-]+)_([\d-]+);type=SINGLE;type=SUMMARY", path)
        if between:
            assert parts.query == "per_page=9999"
            self.accepts.add(request.headers.get("accept"))
            first, last = between.groups()
            return self.json(route, {"links": {}, "invoice": [
                i for i in self.invoices if first <= i["printDate"] <= last]})
        pdf_of = re.fullmatch(SERVICE + r"/documents;type=invoice;id=(\w+)\.pdf;date=([\d-]+)", path)
        if pdf_of:
            return route.fulfill(status=200, content_type="application/pdf", body=pdf(pdf_of[1]))
        script = ""
        if path == "/invoice.html":
            script = "<script>%s</script>" % "".join(
                f"fetch('{SERVICE}/invoices;between={a}-06-01_{b}-06-01;type=SINGLE;type=SUMMARY?per_page=9999',"
                "{headers: {Accept: 'application/vnd.example+json'}});" for a, b in self.lists_asked)
        return route.fulfill(status=200, content_type="text/html",
                             body="<!doctype html><title>Control-Center</title>%s"
                                  "<button onclick=\"window.pressed='pay'\">Jetzt bezahlen</button>" % script)

    @staticmethod
    def json(route, body):
        return route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    def pdfs(self):
        return [path for _method, _host, path in self.asked if "/documents;" in path]

    def lists(self):
        return [path for _method, _host, path in self.asked if "/invoices;" in path]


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
def center():
    return Site()


@pytest.fixture
def page(browser, center, monkeypatch):
    monkeypatch.setattr(site, "PAGE_WAIT_MS", 1500)
    monkeypatch.setattr(site, "SETTLE_MS", 200)
    site.forget_list()
    site._ASKED.clear()
    context = browser.new_context()
    context.route("**/*", center.handle)
    tab = context.new_page()
    tab.goto(site.URLS["documents"])
    # The page asks its lists once it has loaded, and a late one would pass
    # for the run's own.
    for _ in range(1000):
        if len(center.lists()) == len(center.lists_asked):
            break
        tab.wait_for_timeout(5)
    center.asked.clear()
    yield tab
    site.forget_list()
    site._ASKED.clear()
    context.close()


# -- the list ------------------------------------------------------------------

def test_every_year_is_listed_newest_first_and_nothing_is_pressed(page, center):
    docs = site.collect_documents(page)
    assert [d["document_id"] for d in docs] == [
        number(YEAR - back, month) for back in (1, 2, 3, 4) for month in (9, 3)]
    assert {(method, host) for method, host, _ in center.asked} == {("GET", HOST)}
    # Asked the way the page asks, the kind of answer included.
    assert center.accepts == {"application/vnd.example+json"}
    assert page.evaluate("window.pressed") is None


def test_a_year_with_no_invoice_does_not_end_the_archive(page, center):
    center.invoices = [i for i in center.invoices if not i["printDate"].startswith(str(YEAR - 2))]
    assert {d["date"][:4] for d in site.collect_documents(page)} == {str(YEAR - b) for b in (1, 3, 4)}


def test_the_years_the_page_asked_for_are_always_read(page, center):
    """An old contract's page may ask far back, past years with nothing."""
    old = invoice(number(YEAR - 12, 7), f"{YEAR - 12}-07-05")
    center.invoices = [old]
    center.lists_asked = [(YEAR - 13, YEAR)]
    assert [d["document_id"] for d in site.collect_documents(page)] == [number(YEAR - 12, 7)]


def test_an_archive_with_no_invoice_is_an_empty_list(page, center):
    center.invoices = []
    assert site.collect_documents(page) == []


def test_an_invoice_on_the_day_two_years_meet_is_listed_once(page, center):
    day = site._year_before(date.today()).isoformat()
    center.invoices = [invoice("55", day)]
    assert [d["document_id"] for d in site.collect_documents(page)] == ["55"]


def test_an_invoice_with_no_pdf_is_counted_and_left_out(page, center):
    del center.invoices[0]["links"]["invoice-document"]
    assert len(site.collect_documents(page)) == 7 and site.without_pdf() == 1


BAD = {
    "an error": {"status": 500, "content_type": "application/json", "body": '{"message": "PRIVATE"}'},
    "a limit": {"status": 429, "content_type": "application/json", "body": "{}"},
    "no JSON": {"status": 200, "content_type": "application/json", "body": "PRIVATE"},
    "another shape": {"status": 200, "content_type": "application/json", "body": '{"rows": ["PRIVATE"]}'},
    "rows of text": {"status": 200, "content_type": "application/json", "body": '{"invoice": ["PRIVATE"]}'},
}
OUT = {
    "refused": {"status": 401, "content_type": "application/json", "body": "{}"},
    "forbidden": {"status": 403, "content_type": "application/json", "body": "{}"},
    "a page": {"status": 200, "content_type": "text/html", "body": "<p>PRIVATE</p>"},
    "a redirect": {"status": 302, "headers": {"location": "https://elsewhere.example/PRIVATE"}},
}


NEWEST = site._year_before(max(date.today(), date(YEAR, 6, 1)))


def starting(day):
    """The start of the list address for the range that begins on a day."""
    return f"/invoices;between={day}_"


# The run's ranges the page's own two cover, and the first two before them.
OWN = {"the newest": starting(NEWEST), "the page's oldest": starting(f"{YEAR - 2}-06-01")}
OLDER = {YEAR - 3: starting(f"{YEAR - 3}-06-01"), YEAR - 4: starting(f"{YEAR - 4}-06-01")}


def kept(first):
    """The invoice numbers from the day an unread range ends on."""
    return [number(YEAR - back, month) for back in (1, 2, 3, 4) for month in (9, 3)
            if f"{YEAR - back}-{month:02}" >= f"{first + 1}-06"]


@pytest.mark.parametrize("answer", BAD.values(), ids=BAD)
@pytest.mark.parametrize("own", OWN.values(), ids=OWN)
def test_a_list_that_did_not_come_whole_is_no_list(page, center, own, answer):
    """In the range the page itself asks for."""
    center.answers[own] = answer
    with pytest.raises(site.ListStopped) as stop:
        site.collect_documents(page)
    assert site.last_stop() and "PRIVATE" not in site.last_stop() + str(stop.value)
    assert site.cut_short() is None
    assert site.list_ready(page) is (own != OWN["the newest"])


@pytest.mark.parametrize("answer", OUT.values(), ids=OUT)
@pytest.mark.parametrize("own", OWN.values(), ids=OWN)
def test_a_sign_in_in_place_of_a_list_is_a_sign_out(page, center, own, answer):
    center.answers[own] = answer
    with pytest.raises(site.SessionExpired):
        site.collect_documents(page)
    assert "elsewhere.example" not in {host for _method, host, _path in center.asked}


def test_no_range_holds_both_the_pages_own_days_and_older_ones(page, center):
    site.collect_documents(page)
    center.asked.clear()
    site.collect_documents(page)
    edge = f"{YEAR - 2}-06-01"
    ranges = [re.search(r"between=([\d-]+)_([\d-]+)", path).groups() for path in center.lists()]
    assert any(first == edge for first, _last in ranges) and any(last == edge for _first, last in ranges)
    assert not [r for r in ranges if r[0] < edge < r[1]]


@pytest.mark.parametrize("answer", [*BAD.values(), *OUT.values()], ids=[*BAD, *OUT])
@pytest.mark.parametrize("year", OLDER)
def test_an_older_year_that_does_not_read_ends_the_list_there(page, center, year, answer):
    center.answers[OLDER[year]] = answer
    assert [d["document_id"] for d in site.collect_documents(page)] == kept(year)
    short = site.cut_short()
    assert (short["first"], short["last"]) == (year, year + 1) and short["why"]
    assert short["status"] == (answer["status"] if answer["status"] in (401, 403, 429, 500) else 0)
    assert "PRIVATE" not in short["why"]
    # Nothing older than it is asked for.
    assert not [p for p in center.lists() if p.split("between=")[1] < f"{year}-06-01"]


@pytest.mark.parametrize("change", [
    lambda i: i.update(invoiceId=None), lambda i: i["links"].update({"invoice-document": {"href": "x"}}),
    lambda i: i["links"]["invoice-document"].update(invoice("9", "2001-01-05")["links"]["invoice-document"])
    or i.update(printDate="2001-01-05")], ids=["no id", "another address", "another date"])
def test_an_older_year_with_a_row_that_fails_a_check_gives_none_of_its_rows(page, center, change):
    rows = [invoice("7", f"{YEAR - 3}-07-05"), invoice("8", f"{YEAR - 3}-08-05")]
    change(rows[1])
    center.answers[OLDER[YEAR - 3]] = {"status": 200, "content_type": "application/json",
                                       "body": json.dumps({"invoice": rows})}
    assert [d["document_id"] for d in site.collect_documents(page)] == kept(YEAR - 3)
    assert site.cut_short()["first"] == YEAR - 3


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_older_year_is_a_sign_out_when_the_pages_own_range_is_refused_too(page, center, monkeypatch, status):
    out = {"status": status, "content_type": "application/json", "body": "{}"}
    ask = site._ask_list

    def signs_out(tab, asked, first, last):
        if last <= asked["first"]:
            center.answers["/invoices;"] = out
        return ask(tab, asked, first, last)
    monkeypatch.setattr(site, "_ask_list", signs_out)
    with pytest.raises(site.SessionExpired):
        site.collect_documents(page)
    assert site.cut_short() is None


def _link(center, value):
    center.invoices[0]["links"]["invoice-document"] = value


@pytest.mark.parametrize("change", [
    lambda c: c.invoices[0].update(invoiceId=None),
    lambda c: c.invoices[0].update(invoiceId=" "),
    lambda c: c.invoices[0].pop("links"),
    lambda c: _link(c, {"href": f"https://{HOST}{SERVICE}/payments"}),
    lambda c: _link(c, {"href": f"https://elsewhere.example{SERVICE}/documents;type=invoice;id=1.pdf;date=2031-01-01"}),
    lambda c: _link(c, {"path": "documents;type=invoice;id=../pay.pdf;date=2031-01-01"}),
    lambda c: [i["links"].pop("invoice-document") for i in c.invoices],
], ids=["no id", "a blank id", "no links", "another address", "another host", "a path for a number",
        "no PDF at all"])
def test_a_list_that_cannot_be_trusted_stops(page, center, change):
    change(center)
    with pytest.raises(site.ListStopped):
        site.collect_documents(page)


def test_an_answer_that_is_not_for_the_dates_asked_stops(page, center):
    """Else one year's invoices would pass for every year's."""
    center.answers["/invoices;"] = {"status": 200, "content_type": "application/json",
                                    "body": json.dumps({"invoice": center.invoices[:2]})}
    with pytest.raises(site.ListStopped):
        site.collect_documents(page)
    assert "dates" in site.last_stop()


def test_a_full_page_of_invoices_stops(page, center, monkeypatch):
    site.collect_documents(page)
    site._ASKED["asked"]["most"] = 2
    with pytest.raises(site.ListStopped):
        site.collect_documents(page)
    assert "more than one page" in site.last_stop()


def test_an_archive_that_asks_in_another_way_stops_with_nothing_asked(page, center):
    center.lists_asked = []
    with pytest.raises(site.ListStopped):
        site.collect_documents(page)
    assert center.lists() == []


@pytest.mark.parametrize("url,stop", [
    (HOME, site.ListStopped), (f"https://{HOST}/login", site.SessionExpired)])
def test_the_list_is_asked_for_only_on_the_archive(page, center, url, stop):
    page.goto(url)
    center.asked.clear()
    with pytest.raises(stop):
        site.collect_documents(page)
    assert center.asked == []


@pytest.mark.parametrize("script", ["_JSON_JS", "_PDF_JS"])
@pytest.mark.parametrize("path", ["https://elsewhere.example/a", "//elsewhere.example/a",
                                  f"http://{HOST}/a", "https://www.1und1.de/a", f"https://{HOST}:8443/a"])
def test_the_pages_script_asks_no_other_address(page, center, script, path):
    from playwright.sync_api import Error
    with pytest.raises(Error, match="Refusing"):
        site.intake.evaluate(page, getattr(site, script), [path, "x"] if script == "_JSON_JS" else path)
    assert center.asked == []


# -- one PDF ---------------------------------------------------------------------

def test_a_pdf_is_fetched_at_the_address_the_list_gives(page, center, tmp_path):
    docs = site.collect_documents(page)
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is True
    newest = number(YEAR - 1, 9)
    assert center.pdfs() == [f"{SERVICE}/documents;type=invoice;id={newest}.pdf;date={YEAR - 1}-09-05"]
    assert (tmp_path / "a.pdf").read_bytes() == pdf(newest)
    assert page.evaluate("window.pressed") is None


@pytest.mark.parametrize("answer", OUT.values(), ids=OUT)
def test_a_refusal_is_that_invoices_own_when_the_list_still_reads(page, center, tmp_path, answer):
    docs = site.collect_documents(page)
    asked = len(center.lists())
    center.answers[f"/documents;type=invoice;id={docs[0]['document_id']}.pdf"] = answer
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is False
    assert site.last_refusal() == "refused" and len(center.lists()) > asked
    assert site.download_document(page, docs[1], tmp_path / "b.pdf") is True
    assert not (tmp_path / "a.pdf").exists()


@pytest.mark.parametrize("lists,stop", [(OUT["refused"], site.SessionExpired), (BAD["an error"], site.ListStopped)])
def test_a_refusal_with_no_list_behind_it_stops_the_run(page, center, tmp_path, lists, stop):
    docs = site.collect_documents(page)
    center.answers.update({"/documents;": OUT["refused"], "/invoices;": lists})
    with pytest.raises(stop):
        site.download_document(page, docs[0], tmp_path / "a.pdf")


@pytest.mark.parametrize("answer,why", [
    ({"status": 200, "content_type": "application/json", "body": '{"error": 1}'}, "unreadable"),
    ({"status": 200, "content_type": "application/pdf", "body": ""}, "refused"),
    ({"status": 400, "content_type": "application/json", "body": "{}"}, "refused")])
def test_a_file_that_is_no_pdf_is_never_saved(page, center, tmp_path, answer, why):
    docs = site.collect_documents(page)
    center.answers["/documents;"] = answer
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is False
    assert site.last_refusal() == why and list(tmp_path.iterdir()) == []


def test_a_limit_on_downloads_stops_the_run(page, center, tmp_path):
    docs = site.collect_documents(page)
    center.answers["/documents;"] = BAD["a limit"]
    with pytest.raises(site.ListStopped):
        site.download_document(page, docs[0], tmp_path / "a.pdf")


def test_one_file_given_for_two_invoices_is_refused(page, center, tmp_path):
    docs = site.collect_documents(page)
    center.answers["/documents;"] = {"status": 200, "content_type": "application/pdf", "body": pdf("same")}
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is True
    # Asked for again it is still itself.
    assert site.download_document(page, docs[0], tmp_path / "again.pdf") is True
    assert site.download_document(page, docs[1], tmp_path / "b.pdf") is False
    assert site.last_refusal() == "wrong" and not (tmp_path / "b.pdf").exists()


def test_a_refusal_after_which_an_older_year_stops_reading_keeps_what_was_listed(page, center, tmp_path):
    docs = site.collect_documents(page)
    center.answers.update({f"/documents;type=invoice;id={docs[0]['document_id']}.pdf": OUT["refused"],
                           OLDER[YEAR - 4]: BAD["an error"]})
    assert site.download_document(page, docs[0], tmp_path / "a.pdf") is False
    assert site.last_refusal() == "refused" and site.cut_short()
    assert site.download_document(page, docs[-1], tmp_path / "b.pdf") is True


def test_an_invoice_missing_from_a_list_that_ended_early_is_not_called_gone(page, center, tmp_path):
    old = site.collect_documents(page)[-1]
    center.answers[OLDER[YEAR - 4]] = BAD["an error"]
    site.forget_list()
    assert site.download_document(page, old, tmp_path / "a.pdf") is False
    assert site.last_refusal() == "unlisted" and not center.pdfs()


def test_an_invoice_no_longer_listed_is_gone(page, center, tmp_path):
    old = site.collect_documents(page)[0]
    center.invoices = [i for i in center.invoices if old["document_id"] not in i["invoiceId"]]
    site.forget_list()
    assert site.download_document(page, old, tmp_path / "a.pdf") is False
    assert site.last_refusal() == "gone" and not center.pdfs()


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
        site._ASKED.clear()
        try:
            return app_mod.main([*argv, "--config", str(cfg)])
        except SystemExit as stop:
            return stop

    go.out = out
    go.saved = lambda: sorted(p.relative_to(out).as_posix() for p in out.rglob("*.pdf"))
    go.read = lambda name: json.loads((out / name).read_text(encoding="utf-8"))
    return go


EVERYTHING = [f"Rechnungen/{YEAR - back}-{month:02}-05 1&1 Rechnung {number(YEAR - back, month)}.pdf"
              for back in (4, 3, 2, 1) for month in (3, 9)]


def test_a_run_saves_everything_once_and_a_repeat_skips_it(run, center):
    assert run("--all", "--yes") == 0
    assert run.saved() == EVERYTHING
    asked = len(center.pdfs())
    assert run("--all", "--yes") == 0
    assert run.saved() == EVERYTHING and len(center.pdfs()) == asked


def test_a_pilot_takes_the_newest_and_honors_its_cap(run):
    assert run("--pilot", "--max-docs", "2") == 0
    assert run.saved() == EVERYTHING[-2:]


def test_a_run_starts_from_any_page_of_the_control_center(run, page):
    page.goto(HOME)
    assert run("--pilot", "--max-docs", "1") == 0
    assert site.is_archive_url(page.url) and len(run.saved()) == 1


def test_a_year_can_be_chosen(run):
    assert run("--all", "--yes", "--year", str(YEAR - 3)) == 0
    assert run.saved() == EVERYTHING[2:4]


def test_the_first_shells_setting_is_read_as_no_choice(run):
    assert run("--discover", document_types=["Other Document"]) == 0
    assert len(run.read("discovery.json")) == 8


def test_an_invoice_with_no_pdf_is_said(run, center, capsys):
    del center.invoices[0]["links"]["invoice-document"]
    assert run("--discover") == 0
    said = capsys.readouterr().out
    assert "7 invoice(s)" in said and "1 more had no PDF" in said


@pytest.mark.parametrize("answers", [lambda: {OWN["the page's oldest"]: BAD["an error"]},
                                     lambda: {"/invoices;": OUT["refused"]}],
                         ids=["the page's own range", "signed out"])
@pytest.mark.parametrize("command", ["--discover", "--pilot", "--all"])
def test_a_list_that_stops_records_nothing_and_is_never_noted_whole(run, center, command, answers):
    center.answers.update(answers())
    assert isinstance(run(command, "--yes"), SystemExit)
    assert run.read("last-listing.json")["complete"] is False
    assert not run.saved() and not center.pdfs()
    assert not (run.out / "discovery.json").exists() or run.read("discovery.json") == {}


OLD_ANSWERS = {"an error": BAD["an error"], "refused": OUT["refused"], "forbidden": OUT["forbidden"]}


@pytest.mark.parametrize("answer", OLD_ANSWERS.values(), ids=OLD_ANSWERS)
@pytest.mark.parametrize("command,saves", [("--discover", 0), ("--pilot", 3), ("--all", 3)])
def test_an_older_year_that_does_not_read_keeps_the_newer_and_is_said(run, center, capsys, command, saves, answer):
    year, status = YEAR - 3, answer["status"]
    newer = [f for f in EVERYTHING if any(n in f for n in kept(year))]
    assert len(newer) == 3
    center.answers[OLDER[year]] = answer
    assert isinstance(run(command, "--yes"), run_reporting.ListNotRead)
    out = " ".join(capsys.readouterr().out.split())
    assert f"stopped at the year from {year} to {year + 1}" in out and f"answered {status}." in out
    assert "signed out" not in out and "signed you out" not in out and "session has expired" not in out
    assert "PRIVATE" not in out and "The whole invoice archive" not in out
    assert run.saved() == (newer if saves else [])
    assert len(run.read("discovery.json")) == 3
    assert run.read("last-listing.json")["complete"] is False
    wrote = [json.loads(p.read_text(encoding="utf-8")) for p in (run.out / "Diagnostics").glob("failure-*.json")]
    assert [w["extra"]["list_stop"] for w in wrote] == [{"from_year": year, "to_year": year + 1, "status": status}]
    if saves:
        assert f"stopped at:   the year from {year}" in next(run.out.glob("*ummary*.txt")).read_text(encoding="utf-8")


def test_continue_after_a_list_that_ended_early_takes_what_it_lists(run, center, capsys):
    """While the older year still does not read, and once it does."""
    center.answers[OLDER[YEAR - 3]] = BAD["an error"]
    assert isinstance(run("--pilot", "--max-docs", "1"), run_reporting.ListNotRead)
    assert isinstance(run("--resume"), run_reporting.ListNotRead)
    assert run.saved() == EVERYTHING[-3:] and f"from {YEAR - 3} to" in capsys.readouterr().out
    assert run.read("last-listing.json")["complete"] is False
    center.answers.clear()
    assert run("--resume") == 0
    assert run.saved() == EVERYTHING and run.read("last-listing.json")["complete"] is True


def test_continue_after_a_list_that_stopped_reads_it_and_takes_what_is_new(run, center):
    newest = center.invoices.pop(1)
    assert run("--all", "--yes") == 0
    before = run.saved()
    center.invoices.insert(0, newest)
    center.answers["/invoices;"] = BAD["an error"]
    assert isinstance(run("--pilot"), SystemExit)
    center.answers.clear()
    assert run("--resume") == 0
    assert sorted(set(run.saved()) - set(before)) == EVERYTHING[-1:]
    assert run.read("last-listing.json")["complete"] is True


def test_continue_stops_again_while_the_list_still_does_not_read(run, center, capsys):
    assert run("--all", "--yes") == 0
    center.answers["/invoices;"] = BAD["an error"]
    assert isinstance(run("--discover"), SystemExit)
    capsys.readouterr()
    assert isinstance(run("--resume"), SystemExit)
    said = capsys.readouterr().out
    assert "reads it before anything else" in " ".join(said.split()) and "Nothing to" not in said
    assert run.read("last-listing.json")["complete"] is False


def test_continue_after_a_whole_list_takes_only_what_is_left(run, center):
    assert run("--discover") == 0
    assert run("--resume", "--max-docs", "3") == 0
    assert len(run.saved()) == 3
    assert run("--resume") == 0
    assert run.saved() == EVERYTHING and len(center.pdfs()) == 8


def test_an_invoice_that_fails_is_left_for_the_next_run(run, center):
    center.answers[f"/documents;type=invoice;id={number(YEAR - 1, 9)}.pdf"] = BAD["an error"]
    assert run("--all", "--yes") == 1
    assert run.saved() == EVERYTHING[:-1]
    center.answers.clear()
    assert run("--resume") == 0
    assert run.saved() == EVERYTHING


@pytest.mark.parametrize("lists,stopped", [(OUT["refused"], SystemExit), (BAD["an error"], run_reporting.ListNotRead)],
                         ids=["signed out", "the list stops"])
def test_a_stop_partway_keeps_what_was_saved_and_fails_no_invoice(run, center, monkeypatch, lists, stopped):
    real = site.download_document

    def once(page, doc, path):
        done = real(page, doc, path)
        center.answers.update({"/documents;": OUT["refused"], "/invoices;": lists})
        return done
    monkeypatch.setattr(site, "download_document", once)
    assert isinstance(run("--all", "--yes"), stopped)
    assert run.saved() == EVERYTHING[-1:]
    assert [r["state"] for r in run.read("progress.json").values()] == ["Completed"]


def test_a_signed_out_browser_stops_before_anything_is_listed(run, page, center):
    center.signed_out = True
    page.goto(HOME)
    assert isinstance(run("--discover"), SystemExit)
    assert run.read("last-listing.json")["complete"] is False
    assert not center.lists()


def test_a_tab_showing_a_sign_in_is_not_moved_off_it(run, page):
    page.goto(f"https://{HOST}/login")
    assert isinstance(run("--discover"), SystemExit)
    assert page.url == f"https://{HOST}/login"


def test_the_whole_run_needs_a_yes(run, center, monkeypatch):
    monkeypatch.setattr(app_mod, "ask", lambda prompt: "no")
    assert run("--all") == 0
    assert center.asked == [] and not run.saved()
