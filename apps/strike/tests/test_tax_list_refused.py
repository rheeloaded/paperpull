"""Strike refusing the tax forms list is not a sign-out (#274).

An account Strike keeps no tax forms for, one outside the US, answered the
statements list and then 403 for the tax forms list, with a body of
Strike's own and no sign-in page. Every 403 was taken for a sign-out, so
Discover died after the statements list had proven the session. A 403 from
the tax forms list, and only from it, is now proven or disproven by
reading the statements list again. While it still reads, the statements
are kept and taken, and the tax forms list counts as not read for this run,
never as empty, so the listing is not noted whole.

These run the real App and the real strike_site, with the page that
answers Strike's API stood in for by path. Every value is invented.
"""
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import storage  # noqa: F401  binds this provider's AppSpec
import strike_docs as app_mod
import strike_site as site
from paperpull_core import listing
from paperpull_core.journal import Journal
from paperpull_core.models import State
from paperpull_core.run_reporting import ListNotRead
from paperpull_core.testkit import StrictDelivery, sample_pdf

LIST_BODY = {"items": [{"type": "Month", "year": 2026, "month": 10},
                       {"type": "Month", "year": 2026, "month": 9},
                       {"type": "Month", "year": 2026, "month": 8},
                       {"type": "Year", "year": 2025}], "count": 4}
LIST = {"status": 200, "type": "application/json", "json": LIST_BODY}

# The shape of the tester's answer, every value made up.
REFUSAL_BODY = {"message": "Sample refusal words", "code": "QZX_SAMPLE", "type": "SampleType",
                "title": "Sample Title",
                "errorMessage": {"title": "Sample Title", "body": "Sample body words"},
                "status": 403, "traceId": "trace-sample-0001"}
REFUSED = {"status": 403, "type": "application/json", "json": REFUSAL_BODY}
SECRETS = ("Sample refusal words", "QZX_SAMPLE", "SampleType", "Sample Title",
           "Sample body words", "trace-sample-0001")

NO_FORMS = {"status": 200, "type": "application/json", "json": {"items": [], "count": 0}}
FORM = {"id": "orig-111", "year": 2025, "fileName": "Form-QZX-Sample.pdf"}
ONE_FORM = {"status": 200, "type": "application/json", "json": {"items": [FORM], "count": 1}}

TAX_LINE = "Strike would not list tax forms for this account"
FILE_REASON = "the site would not list tax forms for this account"
OLD_WORDS = ("would not list tax forms", "were not read, and this run is not counted")
SIGN_IN_WORDS = ("signed you out", "Sign in again", "session has expired")
REAL_TAX_BYTES = site.tax_bytes
REAL_STATEMENT_BYTES = site.statement_bytes


def answer(status, **kw):
    return dict({"status": status, "type": "application/json", "json": None}, **kw)


class RoutedPage:
    """A signed-in dashboard tab whose Strike API answers by path. Each path
    has a queue of answers, the last of which keeps answering. An answer
    that is an exception is raised. Every path asked is kept, with its
    Accept header."""

    url = "https://dashboard.strike.me/documents"

    def __init__(self, routes):
        self.routes = {p: list(q) for p, q in routes.items()}
        self.asked = []

    def locator(self, sel):
        class L:
            def count(self):
                return 0

            def inner_text(self, timeout=None):
                return ""
        return L()

    def title(self):
        return "Documents"

    def evaluate(self, js, arg=None):
        self.asked.append((arg["path"], arg["accept"]))
        queue = self.routes.get(arg["path"])
        assert queue, "a path with no answer was asked for"
        got = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(got, BaseException):
            raise got
        return dict(got)


def s_routes(tax=REFUSED, again=LIST):
    """Setup S: the statements list, the tax forms list refused, then the
    statements list again."""
    return {site.STATEMENTS_API: [LIST, again], site.TAX_API: [tax]}


def make_app(tmp_path, monkeypatch, routes, *extra, real_failure=False, config=None):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(dict({"output_dir": str(tmp_path / "out"), "owner": "Sample",
                                    "document_types": ["Statement", "Tax Document"],
                                    "min_pdf_bytes": 10, "max_path_length": 240,
                                    "delay_min_seconds": 0, "delay_max_seconds": 0},
                                   **(config or {}))), encoding="utf-8")
    app = app_mod.App(app_mod.build_parser().parse_args(
        ["--config", str(cfg), "--yes", *extra]))
    app._journal = Journal()
    page = RoutedPage(routes)
    app.routed = page
    app.page = lambda: page
    app._on_its_site = lambda: page
    app.check_session = lambda page: None
    app.failures = []
    if not real_failure:
        app.write_failure = lambda *a, **kw: app.failures.append(a)
    monkeypatch.setattr(site, "ensure_statements", lambda page: True)
    app.taken = []

    def statement_bytes(page, year, month, fmt):
        app.taken.append((year, month, fmt))
        if fmt == "pdf":
            return sample_pdf()
        first = app_mod.MONTHS[(month or 1) - 1][:3]
        return (",".join(site.CSV_COLUMNS) + "\n"
                + "r1,%s 15 %d 12:00:00,Deposit,1.00,,,,,,,,\n" % (first, year)).encode()

    def tax_bytes(page, doc_id):
        app.taken.append(("tax", doc_id))
        return sample_pdf()
    monkeypatch.setattr(site, "statement_bytes", statement_bytes)
    monkeypatch.setattr(site, "tax_bytes", tax_bytes)
    return app


def records(app, kind=None):
    return {k: v for k, v in app.discovery.data.items()
            if kind is None or v.get("kind") == kind}


def statement_keys(app):
    return {k for k, v in app.discovery.data.items() if v.get("kind") in ("Month", "Year")}


def said_signed_out(out):
    return any(w in out for w in SIGN_IN_WORDS)


# -- the bug, Discover -------------------------------------------------------------

def test_a_refused_tax_list_keeps_the_statements_and_the_listing_unfinished(
        tmp_path, monkeypatch, capsys):
    """Case 1."""
    app = make_app(tmp_path, monkeypatch, s_routes())
    capsys.readouterr()
    n_new = app.cmd_discover(quiet=True)
    out = capsys.readouterr().out
    assert n_new == 4
    statements = records(app)
    assert len(statements) == 4 and not records(app, "Tax")
    assert {v["state"] for v in statements.values()} == {State.DISCOVERED.value}
    assert listing.last(app) == listing.STOPPED
    assert "session_expired" not in app.stats
    assert out.count(TAX_LINE) == 1, out
    assert not said_signed_out(out), out


def test_the_tax_list_is_asked_once_and_the_statements_list_proves_the_session(
        tmp_path, monkeypatch):
    """Case 2."""
    app = make_app(tmp_path, monkeypatch, s_routes())
    app.cmd_discover(quiet=True)
    assert app.routed.asked == [(site.STATEMENTS_API, "application/json"),
                                (site.TAX_API, "application/json"),
                                (site.STATEMENTS_API, "application/json")]
    assert all(site.API_PATH_RE.match(p) for p, _ in app.routed.asked)
    assert app.taken == [], "Discover downloaded something"


def test_tax_records_are_left_exactly_as_they_were(tmp_path, monkeypatch):
    """Case 3."""
    app = make_app(tmp_path, monkeypatch, s_routes())
    saved = app_mod.App.tax_doc({"id": "orig-111", "year": 2025, "file_name": "Form-A.pdf"})
    saved.category = "Tax Document"
    saved_rec = dict(saved.to_dict(), state=State.COMPLETED.value, downloaded_ok=True,
                     pdf_path=str(tmp_path / "Form-A.pdf"))
    listed = app_mod.App.tax_doc({"id": "corr-222", "year": 2025, "file_name": "Form-B.pdf"})
    listed.category = "Tax Document"
    app.progress.update(saved.key, saved_rec)
    app.discovery.update(listed.key, listed.to_dict())
    app.progress.save()
    app.discovery.save()

    def on_disk(path):
        return json.loads(path.read_text(encoding="utf-8"))
    before_p = json.dumps(on_disk(app.paths.progress_json)[saved.key], sort_keys=True)
    before_d = json.dumps(on_disk(app.paths.discovery_json)[listed.key], sort_keys=True)
    app.cmd_discover(quiet=True)
    app.progress.save()
    app.discovery.save()
    progress, discovery = on_disk(app.paths.progress_json), on_disk(app.paths.discovery_json)
    assert json.dumps(progress[saved.key], sort_keys=True) == before_p
    assert json.dumps(discovery[listed.key], sort_keys=True) == before_d
    assert set(progress) == {saved.key}
    assert {k for k, v in discovery.items() if v.get("kind") == "Tax"} == {listed.key}


@pytest.mark.parametrize("tax", [NO_FORMS, ONE_FORM], ids=["empty", "one form"])
def test_a_tax_list_that_answers_is_read_as_before(tmp_path, monkeypatch, capsys, tax):
    """Case 4."""
    app = make_app(tmp_path, monkeypatch, s_routes(tax=tax))
    app.cmd_discover(quiet=True)
    out = capsys.readouterr().out
    assert listing.last(app) == listing.COMPLETE
    assert TAX_LINE not in out
    taxes = records(app, "Tax")
    assert [v["tax_id"] for v in taxes.values()] == (["orig-111"] if tax is ONE_FORM else [])


def test_a_retried_discover_stays_unfinished_until_the_tax_list_answers(
        tmp_path, monkeypatch, capsys):
    """Case 5."""
    app = make_app(tmp_path, monkeypatch, s_routes())
    app.cmd_discover(quiet=True)
    first = json.dumps(records(app), sort_keys=True)
    capsys.readouterr()
    app2 = make_app(tmp_path, monkeypatch, s_routes())
    assert app2.cmd_discover(quiet=True) == 0
    out = capsys.readouterr().out
    assert json.dumps(records(app2), sort_keys=True) == first
    assert listing.last(app2) == listing.STOPPED
    assert out.count(TAX_LINE) == 1, out
    app3 = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    app3.cmd_discover(quiet=True)
    assert listing.last(app3) == listing.COMPLETE


def test_a_scoped_discover_never_leaves_the_note_complete(tmp_path, monkeypatch):
    """Case 6."""
    whole = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    whole.cmd_discover(quiet=True)
    assert listing.last(whole) == listing.COMPLETE
    app = make_app(tmp_path, monkeypatch, s_routes(), "--year", "2026")
    app.cmd_discover(quiet=True)
    assert {v["period"] for v in records(app).values()} >= {"2026-10", "2026-09", "2026-08"}
    assert listing.last(app) != listing.COMPLETE


# -- Run All, Pilot and Resume ------------------------------------------------------

def test_run_all_saves_every_statement_and_ends_as_a_list_not_read(
        tmp_path, monkeypatch, capsys):
    """Case 7. The run ends on ListNotRead, as a run whose list was not read
    whole, never as a clean run or a sign-out."""
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        app.cmd_run("all")
    out = capsys.readouterr().out
    done = {k: v for k, v in app.progress.data.items()}
    assert len(done) == 4 and {v["state"] for v in done.values()} == {State.COMPLETED.value}
    assert sorted(t for t in app.taken) == sorted([
        (2026, 10, "pdf"), (2026, 10, "csv"), (2026, 9, "pdf"), (2026, 9, "csv"),
        (2026, 8, "pdf"), (2026, 8, "csv"), (2025, None, "csv")])
    assert not [t for t in app.taken if t[0] == "tax"]
    assert "session_expired" not in app.stats
    assert listing.last(app) == listing.STOPPED
    assert out.count(TAX_LINE) == 1, out
    assert not said_signed_out(out), out


def test_pilot_saves_the_newest_two_and_says_the_tax_line(tmp_path, monkeypatch, capsys):
    """Case 8."""
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, s_routes(), config={"pilot_count": 2})
    app.cmd_pilot()
    out = capsys.readouterr().out
    done = {v["period"]: v["state"] for v in app.progress.data.values()}
    assert done == {"2026-10": State.COMPLETED.value, "2026-09": State.COMPLETED.value}
    assert "State:  " + State.COMPLETED.value in out and "No problems detected in the pilot." in out
    assert "session_expired" not in app.stats
    assert out.count(TAX_LINE) == 1, out


def test_resume_takes_what_is_left_and_still_stops_until_the_tax_list_answers(
        tmp_path, monkeypatch, capsys):
    """Case 9."""
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, s_routes())
    app.cmd_discover(quiet=True)
    for key, rec in records(app).items():
        if rec["period"] in ("2026-10", "2025"):
            app.progress.update(key, dict(rec, state=State.COMPLETED.value, downloaded_ok=True,
                                          pdf_ok=True, csv_ok=True))
    app.progress.save()
    app.discovery.save()
    capsys.readouterr()
    again = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        again.cmd_resume()
    out = capsys.readouterr().out
    assert sorted(again.taken) == sorted([(2026, 9, "pdf"), (2026, 9, "csv"),
                                          (2026, 8, "pdf"), (2026, 8, "csv")])
    assert "everything in scope is complete" not in out
    assert "session_expired" not in again.stats

    lists = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    lists.cmd_discover(quiet=True)
    clean = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    clean.cmd_resume()
    assert "everything in scope is complete" in capsys.readouterr().out


def test_capped_resume_reports_the_statement_left_before_it_stops(tmp_path, monkeypatch, capsys):
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, s_routes())
    app.cmd_discover(quiet=True)
    app.discovery.save()
    capsys.readouterr()

    again = make_app(tmp_path, monkeypatch, s_routes(), "--year", "2026", "--max-docs", "1")
    done = next(rec for rec in records(again, "Month").values() if rec["month"] == 10)
    key = app_mod.Document.from_dict(done).key
    again.progress.update(key, dict(done, state=State.COMPLETED.value, downloaded_ok=True,
                                    pdf_ok=True, csv_ok=True))
    with pytest.raises(ListNotRead):
        again.cmd_resume()

    assert again.taken == [(2026, 9, "pdf"), (2026, 9, "csv")]
    out = capsys.readouterr().out
    assert "1 document left for another run" in out
    assert out.index("1 document left for another run") < out.index("Saved:")


def test_capped_resume_leaves_an_unread_tax_form_out_of_the_batch(tmp_path, monkeypatch, capsys):
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, s_routes())
    form = app_mod.App.tax_doc({"id": "sample-111", "year": 2026, "file_name": "Form-Sample.pdf"})
    form.category = "Tax Document"
    app.discovery.update(form.key, form.to_dict())
    app.cmd_discover(quiet=True)
    app.discovery.save()
    capsys.readouterr()

    again = make_app(tmp_path, monkeypatch, s_routes(), "--max-docs", "1")
    with pytest.raises(ListNotRead):
        again.cmd_resume()

    assert again.taken == [(2026, 10, "pdf"), (2026, 10, "csv")]
    assert again.routed.asked == []
    assert again.progress.get(form.key) is None
    assert "3 documents left for another run" in capsys.readouterr().out


def _whole_then(tmp_path, monkeypatch):
    """A whole Discover that lists orig-111 and saves nothing yet."""
    first = make_app(tmp_path, monkeypatch, s_routes(tax=ONE_FORM))
    first.cmd_discover(quiet=True)
    assert listing.last(first) == listing.COMPLETE
    (key,) = records(first, "Tax")
    return key, json.dumps(first.discovery.get(key), sort_keys=True)


def test_a_refused_reread_for_one_form_leaves_it_and_takes_the_statements(
        tmp_path, monkeypatch, capsys):
    """Case 10, through Resume, where _tax_id reads the tax forms list for
    the form, gets REFUSED, then reads the statements list. The run takes
    the statements after it and ends on ListNotRead."""
    StrictDelivery().install(monkeypatch)
    key, before = _whole_then(tmp_path, monkeypatch)
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, {site.STATEMENTS_API: [LIST],
                                           site.TAX_API: [REFUSED]})
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    out = capsys.readouterr().out
    assert json.dumps(app.discovery.get(key), sort_keys=True) == before
    assert app.progress.get(key) is None, "the form's record was written"
    assert not [t for t in app.taken if t[0] == "tax"]
    assert len([t for t in app.taken if t[2] == "pdf"]) == 3
    assert {v["state"] for v in app.progress.data.values()} == {State.COMPLETED.value}
    assert listing.last(app) == listing.STOPPED
    assert app.stats["failed"] == 0 and app.stats["manual_review"] == 0
    assert [p for p, _ in app.routed.asked].count(site.TAX_API) == 1
    assert out.count(TAX_LINE) == 1, out
    assert not said_signed_out(out), out


def test_run_all_ends_saying_why_without_asking_for_another_run(
        tmp_path, monkeypatch, capsys):
    """Review finding 1. Running again cannot make Strike list tax forms, so
    the closing words say the statements were saved and the tax forms were
    not read, and never send the person to the browser or to another run.
    The listing stays unread and the run leaves on ListNotRead."""
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        app.cmd_run("all")
    out = " ".join(capsys.readouterr().out.split())
    assert "Look at the browser window" not in out, out
    assert "either of which reads the list first" not in out, out
    assert "statements were saved" in out, out
    assert "so the tax forms were not read" in out, out
    assert listing.last(app) == listing.STOPPED


GENERIC_STOP = ("This run stops here", "Look at the browser window",
                "either of which reads the list first")


def _plain_end(out):
    out = " ".join(out.split())
    for words in GENERIC_STOP:
        assert words not in out, out
    assert "statements were saved" in out, out
    assert "so the tax forms were not read" in out, out


def test_a_resume_that_meets_the_refusal_ends_in_strikes_own_words(
        tmp_path, monkeypatch, capsys):
    """Review finding 1, for Resume. The refusal is met in this Resume, by
    the tax forms list read again for a form."""
    StrictDelivery().install(monkeypatch)
    _whole_then(tmp_path, monkeypatch)
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, {site.STATEMENTS_API: [LIST],
                                           site.TAX_API: [REFUSED]})
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    _plain_end(capsys.readouterr().out)
    assert listing.last(app) == listing.STOPPED


def test_a_resume_after_a_refused_run_all_ends_in_strikes_own_words(
        tmp_path, monkeypatch, capsys):
    """Review finding 1, for Resume. The refusal was met by the Run All
    before it, and nothing is left to take."""
    StrictDelivery().install(monkeypatch)
    run = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        run.cmd_run("all")
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    _plain_end(capsys.readouterr().out)
    assert app.routed.asked == [], "a Resume with nothing left asked Strike for something"
    assert listing.last(app) == listing.STOPPED


def test_a_resume_after_a_list_that_stopped_otherwise_keeps_the_core_words(
        tmp_path, monkeypatch, capsys):
    """A refusal is not taken for the cause of a later listing that stopped
    for another reason. That Resume ends as every app's does."""
    refused = make_app(tmp_path, monkeypatch, s_routes())
    refused.cmd_discover(quiet=True)
    broken = make_app(tmp_path, monkeypatch, {
        site.STATEMENTS_API: [answer(200, json={"items": "x"})], site.TAX_API: [NO_FORMS]})
    with pytest.raises(SystemExit):
        broken.cmd_discover(quiet=True)
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    out = " ".join(capsys.readouterr().out.split())
    assert "This run stops here" in out, out
    assert "so the tax forms were not read" not in out, out


def test_a_form_not_taken_adds_nothing_to_the_duplicate_names(tmp_path, monkeypatch):
    """Review nit 4. A tax form left as it was, because Strike would not list
    tax forms, was never saved under any name, so a file already at its
    name is no duplicate of it."""
    StrictDelivery().install(monkeypatch)
    key, _ = _whole_then(tmp_path, monkeypatch)
    app = make_app(tmp_path, monkeypatch, {site.STATEMENTS_API: [LIST],
                                           site.TAX_API: [REFUSED]})
    (doc,) = [d for d in app._select() if d.kind == "Tax"]
    name = app_mod.build_pdf_filename(doc.date, doc.summary, "", record=doc)
    folder = app.paths.folder_for(doc.category)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(b"a file already there")
    app.process([doc])
    assert app.progress.get(key) is None
    assert app.stats["duplicate_filenames"] == 0


def test_run_all_after_a_whole_discover_leaves_the_form_as_it_was(
        tmp_path, monkeypatch, capsys):
    """Case 10, through Run All, whose own Discover gets REFUSED, so the
    form is not asked for again and is left as it was. The run ends on
    ListNotRead."""
    StrictDelivery().install(monkeypatch)
    key, before = _whole_then(tmp_path, monkeypatch)
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        app.cmd_run("all")
    out = capsys.readouterr().out
    assert json.dumps(app.discovery.get(key), sort_keys=True) == before
    assert app.progress.get(key) is None
    assert not [t for t in app.taken if t[0] == "tax"]
    assert len([v for v in app.progress.data.values() if v["state"] == State.COMPLETED.value]) == 4
    assert listing.last(app) == listing.STOPPED
    assert [p for p, _ in app.routed.asked].count(site.TAX_API) == 1
    assert out.count(TAX_LINE) == 1, out


# -- the no_tax_section setting (#305) -----------------------------------------------

HINT = "turn on no_tax_section in config.json"
ON = {"no_tax_section": True}
MARK = ".tax-forms-unread"


def off_routes():
    """The routes with no tax forms path at all, so asking for it fails."""
    return {site.STATEMENTS_API: [LIST]}


def tax_asked(app):
    return [p for p, _ in app.routed.asked if p.startswith(site.TAX_API)]


def test_off_by_default_a_refused_run_all_still_stops_and_gains_one_line(
        tmp_path, monkeypatch, capsys):
    """Off, the 403 behaves as before #305: the listing stays stopped, a
    failure is written, and Run All leaves on ListNotRead. The stop gains
    one plain line that does not state the cause as fact."""
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        app.cmd_run("all")
    out = " ".join(capsys.readouterr().out.split())
    assert listing.last(app) == listing.STOPPED
    assert [f[0] for f in app.failures] == ["read the tax forms list"]
    assert "statements were saved" in out and "so the tax forms were not read" in out
    assert out.count("If your Strike account has no tax section") == 1, out
    assert HINT in out and "European accounts do not" in out
    assert "Look at the browser window" not in out


def test_off_a_refused_resume_says_the_line_too(tmp_path, monkeypatch, capsys):
    StrictDelivery().install(monkeypatch)
    run = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        run.cmd_run("all")
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    out = " ".join(capsys.readouterr().out.split())
    assert HINT in out, out
    assert listing.last(app) == listing.STOPPED


@pytest.mark.parametrize("value", ["true", "yes", 1, "on", None, [True], {}],
                         ids=["string true", "yes", "one", "on", "none", "list", "dict"])
def test_a_value_that_is_not_a_bool_true_is_off(tmp_path, monkeypatch, capsys, value):
    app = make_app(tmp_path, monkeypatch, s_routes(), config={"no_tax_section": value})
    assert app.no_tax_section is False
    app.cmd_discover(quiet=True)
    assert listing.last(app) == listing.STOPPED
    assert tax_asked(app) == [site.TAX_API]


def test_false_is_off(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, s_routes(), config={"no_tax_section": False})
    assert app.no_tax_section is False


def test_on_discover_never_asks_for_the_tax_list_and_is_whole(
        tmp_path, monkeypatch, capsys):
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    assert app.cmd_discover(quiet=True) == 4
    out = capsys.readouterr().out
    assert tax_asked(app) == [], "the tax endpoint was asked for"
    assert [p for p, _ in app.routed.asked] == [site.STATEMENTS_API]
    assert listing.last(app) == listing.COMPLETE
    assert out.count("no_tax_section is on") == 1, out
    assert app.failures == []
    assert not records(app, "Tax")


def test_on_run_all_and_resume_end_clean_and_never_ask_for_a_tax_form(
        tmp_path, monkeypatch, capsys):
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    app.cmd_run("all")
    out = " ".join(capsys.readouterr().out.split())
    assert tax_asked(app) == []
    assert listing.last(app) == listing.COMPLETE
    assert app.failures == []
    assert len(app.progress.data) == 4
    assert not [t for t in app.taken if t[0] == "tax"]
    for words in GENERIC_STOP + OLD_WORDS + (HINT,):
        assert words not in out, out
    again = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    again.cmd_resume()
    assert tax_asked(again) == [] and again.failures == []
    assert listing.last(again) == listing.COMPLETE


def test_on_a_sign_out_of_the_statements_list_still_stops(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, {site.STATEMENTS_API: [answer(401)]}, config=ON)
    with pytest.raises(site.SessionExpired):
        app.cmd_discover(quiet=True)
    assert listing.last(app) == listing.STOPPED
    assert tax_asked(app) == []


def test_on_diagnose_never_asks_for_the_tax_list(tmp_path, monkeypatch):
    monkeypatch.setattr(site, "survey", lambda page, *a, **kw: {"pages": [], "responses": []})
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    app.cmd_diagnose()
    info = json.loads((app.paths.diagnostics / "diagnose-documents.json")
                      .read_text(encoding="utf-8"))
    assert tax_asked(app) == []
    assert info["collected"] == 4 and info["tax_forms_read"] is False
    assert "error" not in info


def _hold_a_tax_record(app, where):
    form = app_mod.App.tax_doc({"id": "orig-111", "year": 2025, "file_name": "Form-A.pdf"})
    form.category = "Tax Document"
    store = app.discovery if where == "discovery" else app.progress
    store.update(form.key, dict(form.to_dict(), state=State.COMPLETED.value))
    store.save()
    return form.key, json.dumps(store.data[form.key], sort_keys=True)


@pytest.mark.parametrize("where", ["discovery", "progress"])
@pytest.mark.parametrize("command", ["discover", "run", "resume"])
def test_on_with_a_tax_form_on_record_stops_and_leaves_the_records(
        tmp_path, monkeypatch, capsys, where, command):
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    key, before = _hold_a_tax_record(app, where)
    capsys.readouterr()
    again = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    with pytest.raises(SystemExit):
        {"discover": lambda: again.cmd_discover(quiet=True),
         "run": lambda: again.cmd_run("all"),
         "resume": again.cmd_resume}[command]()
    out = " ".join(capsys.readouterr().out.split())
    store = again.discovery if where == "discovery" else again.progress
    assert json.dumps(store.data[key], sort_keys=True) == before
    assert "contradicts it" in out, out
    assert [f[0] for f in again.failures] == ["read the tax forms list"]
    assert listing.last(again) == listing.STOPPED
    assert again.routed.asked == [], "Strike was asked for something"
    assert again.taken == []


def test_the_contradiction_words_survive_in_the_real_failure_file(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON, real_failure=True)
    _hold_a_tax_record(app, "discovery")
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    (path,) = _failure_files(app)
    body = path.read_text(encoding="utf-8")
    assert "a tax form is on record for an account with no tax section" in body


def test_on_process_never_asks_for_a_tax_form_it_is_handed(tmp_path, monkeypatch):
    """The last guard, below the contradiction check: a tax form handed to
    process is not asked for while the setting is on."""
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    form = app_mod.App.tax_doc({"id": "orig-111", "year": 2025, "file_name": "Form-A.pdf"})
    form.category = "Tax Document"
    app.process([form])
    assert tax_asked(app) == [] and app.routed.asked == []
    assert app.taken == [] and app.stats["failed"] == 0


def test_a_tax_record_with_the_setting_off_is_no_contradiction(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, s_routes(tax=ONE_FORM))
    _hold_a_tax_record(app, "discovery")
    app.cmd_discover(quiet=True)
    assert listing.last(app) == listing.COMPLETE


@pytest.mark.parametrize("config", [None, ON], ids=["off", "on"])
def test_a_mark_an_older_run_left_is_taken_away_by_the_next_listing(
        tmp_path, monkeypatch, config):
    """The real .tax-forms-unread file, beside last-listing.json."""
    routes = off_routes() if config else s_routes(tax=NO_FORMS)
    app = make_app(tmp_path, monkeypatch, routes, config=config)
    mark = app.paths.last_listing.with_name(MARK)
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text("2026-11-30T00:00:00Z\n", encoding="utf-8")
    app.cmd_discover(quiet=True)
    assert not mark.exists(), "the old mark was left"


def test_on_a_mark_an_older_run_left_does_not_stop_a_run(tmp_path, monkeypatch):
    StrictDelivery().install(monkeypatch)
    old = make_app(tmp_path, monkeypatch, s_routes())
    with pytest.raises(ListNotRead):
        old.cmd_run("all")
    assert old.paths.last_listing.with_name(MARK).exists()
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    assert app._tax_left_unread() is False
    app.cmd_run("all")
    assert listing.last(app) == listing.COMPLETE


NOT_ASKED = ".tax-forms-not-asked"


def _not_asked_mark(app):
    return app.paths.last_listing.with_name(NOT_ASKED)


def test_on_writes_the_not_asked_mark_and_a_scoped_run_leaves_it(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    app.cmd_discover(quiet=True)
    assert _not_asked_mark(app).exists()
    scoped2 = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS), "--year", "2026")
    scoped2.cmd_discover(quiet=True)
    assert _not_asked_mark(scoped2).exists(), "a scoped listing took the mark away"


def test_a_scoped_listing_with_the_setting_on_writes_the_mark_and_an_off_resume_stops(
        tmp_path, monkeypatch, capsys):
    """A fresh install: a scoped Discover with the setting on, then the
    setting off and a Resume. The records say nothing of tax forms, so the
    mark must."""
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, off_routes(), "--year", "2026", config=ON)
    app.cmd_discover(quiet=True)
    assert _not_asked_mark(app).exists()
    capsys.readouterr()
    off = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS), "--year", "2026")
    with pytest.raises(ListNotRead):
        off.cmd_resume()
    out = " ".join(capsys.readouterr().out.split())
    assert "everything in scope is complete" not in out, out
    assert "no_tax_section on" in out, out


def test_the_mark_that_cannot_be_written_stops_before_anything_is_listed(
        tmp_path, monkeypatch, capsys):
    """Fails closed: no record, no whole note, a failure with the app's own
    words, and the next off Resume does not end clean."""
    real = app_mod.atomic_write_text

    def refuse(path, text, *a, **kw):
        if Path(path).name == NOT_ASKED:
            raise OSError("no room")
        return real(path, text, *a, **kw)
    monkeypatch.setattr(app_mod, "atomic_write_text", refuse)
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON, real_failure=True)
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    assert listing.last(app) == listing.STOPPED
    assert not records(app)
    assert app.routed.asked == []
    (path,) = _failure_files(app)
    assert "the note of no tax forms could not be saved" in path.read_text(
        encoding="utf-8")
    monkeypatch.setattr(app_mod, "atomic_write_text", real)
    off = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    with pytest.raises(ListNotRead):
        off.cmd_resume()


def test_a_scoped_off_run_is_judged_by_its_own_listing_not_an_earlier_mark(
        tmp_path, monkeypatch, capsys):
    StrictDelivery().install(monkeypatch)
    make_app(tmp_path, monkeypatch, off_routes(), config=ON).cmd_discover(quiet=True)
    scoped = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS), "--year", "2026")
    scoped.cmd_run("all")
    out = " ".join(capsys.readouterr().out.split())
    assert "Run Discover or Run All" not in out, out
    assert site.TAX_API in tax_asked(scoped)
    assert _not_asked_mark(scoped).exists(), "a scoped run took the mark away"
    later = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    with pytest.raises(ListNotRead):
        later.cmd_resume()


def test_on_then_off_resume_does_not_end_clean(tmp_path, monkeypatch, capsys):
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    app.cmd_run("all")
    assert listing.last(app) == listing.COMPLETE
    capsys.readouterr()
    off = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    with pytest.raises(ListNotRead):
        off.cmd_resume()
    out = " ".join(capsys.readouterr().out.split())
    assert "everything in scope is complete" not in out, out
    assert "no_tax_section on" in out and "Run Discover or Run All" in out, out
    assert off.routed.asked == [], "a Resume asked Strike for something"
    assert _not_asked_mark(off).exists()


def test_on_then_off_run_all_asks_for_tax_forms_and_ends_clean(
        tmp_path, monkeypatch, capsys):
    StrictDelivery().install(monkeypatch)
    make_app(tmp_path, monkeypatch, off_routes(), config=ON).cmd_run("all")
    app = make_app(tmp_path, monkeypatch, s_routes(tax=ONE_FORM))
    app.cmd_run("all")
    assert tax_asked(app) == [site.TAX_API] or site.TAX_API in tax_asked(app)
    assert not _not_asked_mark(app).exists()
    assert listing.last(app) == listing.COMPLETE
    assert len(records(app, "Tax")) == 1
    assert ("tax", "orig-111") in app.taken


def test_off_on_off_ends_clean_once_discover_read_the_tax_list(tmp_path, monkeypatch, capsys):
    StrictDelivery().install(monkeypatch)
    make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS)).cmd_run("all")
    make_app(tmp_path, monkeypatch, off_routes(), config=ON).cmd_discover(quiet=True)
    stopped = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    with pytest.raises(ListNotRead):
        stopped.cmd_resume()
    make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS)).cmd_discover(quiet=True)
    capsys.readouterr()
    clean = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    clean.cmd_resume()
    assert "everything in scope is complete" in capsys.readouterr().out
    assert not _not_asked_mark(clean).exists()


def test_on_resume_with_the_mark_is_clean(tmp_path, monkeypatch, capsys):
    StrictDelivery().install(monkeypatch)
    make_app(tmp_path, monkeypatch, off_routes(), config=ON).cmd_run("all")
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, off_routes(), config=ON)
    app.cmd_resume()
    assert "everything in scope is complete" in capsys.readouterr().out


def test_off_discover_that_does_not_read_the_tax_list_keeps_the_not_asked_mark(
        tmp_path, monkeypatch):
    make_app(tmp_path, monkeypatch, off_routes(), config=ON).cmd_discover(quiet=True)
    app = make_app(tmp_path, monkeypatch, s_routes(tax=answer(500, type="text/plain")))
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    assert _not_asked_mark(app).exists()
    assert listing.last(app) == listing.STOPPED


@pytest.mark.parametrize("config, words", [
    (ON, "Tax forms were not asked for, because no_tax_section is on"),
    (None, "Strike would not list tax forms for this account")],
    ids=["on", "off"])
def test_diagnose_says_whether_tax_forms_were_asked(tmp_path, monkeypatch, capsys, config, words):
    monkeypatch.setattr(site, "survey", lambda page, *a, **kw: {"pages": [], "responses": []})
    app = make_app(tmp_path, monkeypatch, off_routes() if config else s_routes(), config=config)
    app.cmd_diagnose()
    out = " ".join(capsys.readouterr().out.split())
    assert words in out, out
    if config:
        assert "would not list" not in out, out


@pytest.mark.parametrize("tax", [
    answer(500, type="text/plain"), answer(404), answer(200, type="text/html"),
    answer(200, json={"items": "x"}),
    {"status": 200, "type": "application/json",
     "json": {"items": [FORM], "count": 5}}],
    ids=["500", "404", "html", "unreadable", "stops partway"])
def test_off_any_other_tax_list_failure_still_stops(tmp_path, monkeypatch, capsys, tax):
    app = make_app(tmp_path, monkeypatch, s_routes(tax=tax))
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    assert listing.last(app) == listing.STOPPED
    assert [f[0] for f in app.failures] == ["read the documents list"]


@pytest.mark.parametrize("which", ["tax form", "statement"])
def test_a_403_on_a_download_stays_a_sign_out(tmp_path, monkeypatch, capsys, which):
    """Case 11."""
    key, _ = _whole_then(tmp_path, monkeypatch)
    app = make_app(tmp_path, monkeypatch, {
        site.STATEMENTS_API: [LIST], site.TAX_API: [ONE_FORM],
        site.TAX_API + "/orig-111/download": [answer(403)],
        site.statement_path(2026, 10): [answer(403)]})
    monkeypatch.setattr(site, "tax_bytes", REAL_TAX_BYTES)
    monkeypatch.setattr(site, "statement_bytes", REAL_STATEMENT_BYTES)
    if which == "tax form":
        docs = [d for d in app._select() if d.kind == "Tax"]
    else:
        docs = [d for d in app._select() if d.period == "2026-10"]
    capsys.readouterr()
    with pytest.raises(SystemExit):
        app.process(docs)
    out = capsys.readouterr().out
    assert "Everything downloaded so far is saved" in out
    assert app.stats["session_expired"] == 1
    assert all((app.progress.get(d.key) or {}).get("state") != State.FAILED.value for d in docs)


# -- Diagnose ----------------------------------------------------------------------

def test_diagnose_counts_the_statements_and_says_the_tax_list_was_not_read(
        tmp_path, monkeypatch):
    """Case 12."""
    monkeypatch.setattr(site, "survey", lambda page, *a, **kw: {"pages": [], "responses": []})
    app = make_app(tmp_path, monkeypatch, s_routes())
    app.cmd_diagnose()
    info = json.loads((app.paths.diagnostics / "diagnose-documents.json")
                      .read_text(encoding="utf-8"))
    assert info["collected"] == 4
    assert info["samples"] and {s["category"] for s in info["samples"]} == {"Statement"}
    assert "SessionExpired" not in str(info.get("error", ""))
    assert "error" not in info
    assert info["tax_forms_read"] is False


def test_diagnose_with_a_signed_out_statements_list_is_as_before(tmp_path, monkeypatch):
    """Case 13."""
    monkeypatch.setattr(site, "survey", lambda page, *a, **kw: {"pages": [], "responses": []})
    app = make_app(tmp_path, monkeypatch, {site.STATEMENTS_API: [answer(401)],
                                           site.TAX_API: [NO_FORMS]})
    app.cmd_diagnose()
    info = json.loads((app.paths.diagnostics / "diagnose-documents.json")
                      .read_text(encoding="utf-8"))
    assert info["collected"] == 0
    assert info["error"].startswith("SessionExpired")


# -- a real sign-out stays SessionExpired ---------------------------------------------

def _signed_out_after(app, capsys, out_before=""):
    out = out_before + capsys.readouterr().out
    assert not records(app), "a statement was recorded"
    assert listing.last(app) == listing.STOPPED
    assert TAX_LINE not in out, out


@pytest.mark.parametrize("routes", [
    {site.STATEMENTS_API: [LIST], site.TAX_API: [answer(401)]},
    {site.STATEMENTS_API: [answer(401)], site.TAX_API: [NO_FORMS]},
    {site.STATEMENTS_API: [answer(403)], site.TAX_API: [NO_FORMS]},
], ids=["401 on the tax list", "401 on the statements list", "403 on the statements list"])
def test_a_real_sign_out_stays_a_sign_out(tmp_path, monkeypatch, capsys, routes):
    """Case 14."""
    app = make_app(tmp_path, monkeypatch, routes)
    with pytest.raises(site.SessionExpired):
        app.cmd_discover(quiet=True)
    _signed_out_after(app, capsys)


@pytest.mark.parametrize("status", [401, 403])
def test_a_sign_out_between_the_two_calls_is_a_sign_out(tmp_path, monkeypatch, capsys, status):
    """Case 15."""
    key, before = _whole_then(tmp_path, monkeypatch)
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, s_routes(again=answer(status)))
    n_before = len(records(app))
    with pytest.raises(site.SessionExpired):
        app.cmd_discover(quiet=True)
    out = capsys.readouterr().out
    assert len(records(app)) == n_before
    assert json.dumps(app.discovery.get(key), sort_keys=True) == before
    assert listing.last(app) == listing.STOPPED
    assert TAX_LINE not in out


@pytest.mark.parametrize("again", [
    answer(200, type="text/html"), answer(200, json={}), answer(500, type="text/plain")],
    ids=["html", "empty", "500"])
def test_a_reread_that_does_not_prove_the_session_stops_as_signed_out(
        tmp_path, monkeypatch, capsys, again):
    """Case 16. The refusal then stands unexplained, so it stops as the sign-out
    it was taken for before."""
    app = make_app(tmp_path, monkeypatch, s_routes(again=again))
    with pytest.raises(site.SessionExpired):
        app.cmd_discover(quiet=True)
    _signed_out_after(app, capsys)


@pytest.mark.parametrize("tax", [answer(403), answer(403, type="text/html")],
                         ids=["no body", "html body"])
def test_the_rule_keys_on_the_call_never_the_body(tmp_path, monkeypatch, capsys, tax):
    """Case 17."""
    app = make_app(tmp_path, monkeypatch, s_routes(tax=tax))
    assert app.cmd_discover(quiet=True) == 4
    assert listing.last(app) == listing.STOPPED
    assert capsys.readouterr().out.count(TAX_LINE) == 1


@pytest.mark.parametrize("routes", [
    {site.STATEMENTS_API: [LIST], site.TAX_API: [KeyboardInterrupt()]},
    {site.STATEMENTS_API: [LIST, KeyboardInterrupt()], site.TAX_API: [REFUSED]},
], ids=["tax read", "reread"])
def test_an_interrupt_propagates(tmp_path, monkeypatch, routes):
    """Case 18."""
    app = make_app(tmp_path, monkeypatch, routes)
    with pytest.raises(KeyboardInterrupt):
        app.cmd_discover(quiet=True)
    assert not records(app)
    assert listing.last(app) == listing.STOPPED


# -- privacy -----------------------------------------------------------------------

def _no_secret_anywhere(app, text):
    for s in SECRETS:
        assert s not in text, s
    for path in app.paths.root.rglob("*"):
        if path.is_file() and path.suffix in (".json", ".csv", ".txt", ".log"):
            body = path.read_text(encoding="utf-8", errors="replace")
            for s in SECRETS:
                assert s not in body, (path.name, s)


def _failure_files(app):
    return [p for p in app.paths.diagnostics.rglob("*") if p.is_file()
            and p.name.startswith("failure")]


def test_nothing_of_the_refusal_reaches_a_file_or_the_screen(
        tmp_path, monkeypatch, capsys, caplog):
    """Case 21, for Discover and Run All, with the real failure file."""
    StrictDelivery().install(monkeypatch)
    with caplog.at_level(logging.INFO):
        app = make_app(tmp_path, monkeypatch, s_routes(), real_failure=True)
        app.cmd_discover(quiet=True)
        (tmp_path / "run").mkdir()
        run = make_app(tmp_path / "run", monkeypatch, s_routes(), real_failure=True)
        with pytest.raises(ListNotRead):
            run.cmd_run("all")
        run.write_run_summary()
    text = capsys.readouterr().out + caplog.text
    _no_secret_anywhere(app, text)
    _no_secret_anywhere(run, text)
    for one in (app, run):
        files = _failure_files(one)
        assert len(files) == 1, "one failure file a run"
        for f in files:
            body = f.read_text(encoding="utf-8")
            assert FILE_REASON in body, "the tax forms line did not survive shaping whole"


def test_nothing_of_the_refusal_reaches_diagnose(tmp_path, monkeypatch, capsys, caplog):
    """Case 21, for Diagnose."""
    monkeypatch.setattr(site, "survey", lambda page, *a, **kw: {"pages": [], "responses": []})
    with caplog.at_level(logging.INFO):
        app = make_app(tmp_path, monkeypatch, s_routes(), real_failure=True)
        app.cmd_diagnose()
    _no_secret_anywhere(app, capsys.readouterr().out + caplog.text)


@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
def test_diagnose_survey_follows_no_link_when_on(tmp_path, monkeypatch, on):
    """A survey that follows a Tax Documents link asks Strike for tax forms.
    With the setting on it follows none, and with it off it is as before."""
    seen = []

    def survey(page, dwell_ms=4000, max_follow=4):
        seen.append(max_follow)
        if max_follow:
            page.evaluate("click", {"path": site.TAX_API, "accept": "application/json"})
        return {"pages": [], "responses": []}
    monkeypatch.setattr(site, "survey", survey)
    routes = off_routes() if on else s_routes(tax=NO_FORMS)
    app = make_app(tmp_path, monkeypatch, routes, config=ON if on else None)
    app.cmd_diagnose()
    if on:
        assert seen == [0] and tax_asked(app) == []
    else:
        assert seen == [4] and tax_asked(app)


@pytest.mark.parametrize("error", [PermissionError("no"), OSError(5, "io")],
                         ids=["permission", "io"])
def test_a_note_that_cannot_be_looked_for_counts_as_there(tmp_path, monkeypatch, capsys, error):
    """Fails closed: after a statements-only listing, an off Resume whose
    lookup of the not-asked note raises must not end clean."""
    StrictDelivery().install(monkeypatch)
    make_app(tmp_path, monkeypatch, off_routes(), config=ON).cmd_run("all")
    _not_asked_mark(make_app(tmp_path, monkeypatch, off_routes())).unlink()
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    real = app_mod.os.stat

    def stat(path, *a, **kw):
        if Path(path).name == NOT_ASKED:
            raise error
        return real(path, *a, **kw)
    monkeypatch.setattr(app_mod.os, "stat", stat)
    with pytest.raises(ListNotRead):
        app.cmd_resume()
    out = " ".join(capsys.readouterr().out.split())
    assert "everything in scope is complete" not in out, out
    assert "no_tax_section on" in out, out
