"""Strike refusing the tax forms list is not a sign-out (#274), and with the
statements list read whole it is no stop either (#305).

An account Strike keeps no tax forms for, one outside the US, answered the
statements list and then 403 for the tax forms list, with a body of
Strike's own and no sign-in page. Every 403 was taken for a sign-out, so
Discover died after the statements list had proven the session. A 403 from
the tax forms list, and only from it, is now proven or disproven by
reading the statements list again. While it still reads, the statements
are kept and taken, and the tax forms list counts as not read for this run,
never as empty: no tax record is touched and no tax form is asked for.
Strike lists no tax forms for such an account (European accounts have no tax
section), so the run is a whole one for its statements, ends clean, says so
once and writes no failure file (#305).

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

TAX_LINE = "Strike lists no tax forms for this account"
OLD_WORDS = ("would not list tax forms", "were not read, and this run is not counted",
             "not noted as read whole")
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

def test_a_refused_tax_list_keeps_the_statements_and_the_listing_whole(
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
    assert listing.last(app) == listing.COMPLETE
    assert "session_expired" not in app.stats
    assert out.count(TAX_LINE) == 1, out
    assert not said_signed_out(out), out
    assert not any(w in out for w in OLD_WORDS), out
    assert app.failures == [], "a failure was written for an account with no tax section"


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


def test_a_retried_discover_is_whole_again_and_says_the_line_once(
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
    assert listing.last(app2) == listing.COMPLETE
    assert out.count(TAX_LINE) == 1, out
    app3 = make_app(tmp_path, monkeypatch, s_routes(tax=NO_FORMS))
    app3.cmd_discover(quiet=True)
    assert listing.last(app3) == listing.COMPLETE


def test_a_scoped_discover_never_leaves_the_note_complete(tmp_path, monkeypatch):
    """Case 6."""
    app = make_app(tmp_path, monkeypatch, s_routes(), "--year", "2026")
    app.cmd_discover(quiet=True)
    assert {v["period"] for v in records(app).values()} >= {"2026-10", "2026-09", "2026-08"}
    assert listing.last(app) != listing.COMPLETE


# -- Run All, Pilot and Resume ------------------------------------------------------

def test_run_all_saves_every_statement_and_ends_clean(
        tmp_path, monkeypatch, capsys):
    """Case 7 (#305). The run ends as a clean, whole run, never as a stop or
    a sign-out, with no failure and no advice to run again."""
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, s_routes())
    app.cmd_run("all")
    out = capsys.readouterr().out
    done = {k: v for k, v in app.progress.data.items()}
    assert len(done) == 4 and {v["state"] for v in done.values()} == {State.COMPLETED.value}
    assert sorted(t for t in app.taken) == sorted([
        (2026, 10, "pdf"), (2026, 10, "csv"), (2026, 9, "pdf"), (2026, 9, "csv"),
        (2026, 8, "pdf"), (2026, 8, "csv"), (2025, None, "csv")])
    assert not [t for t in app.taken if t[0] == "tax"]
    assert "session_expired" not in app.stats
    assert listing.last(app) == listing.COMPLETE
    assert out.count(TAX_LINE) == 1, out
    assert not said_signed_out(out), out
    assert app.failures == []
    assert app.stats["failed"] == 0 and app.stats["manual_review"] == 0
    assert "run again" not in out.lower() and "Run All again" not in out, out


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


def test_resume_takes_what_is_left_and_ends_clean(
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
    the statements after it and ends clean (#305)."""
    StrictDelivery().install(monkeypatch)
    key, before = _whole_then(tmp_path, monkeypatch)
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, {site.STATEMENTS_API: [LIST],
                                           site.TAX_API: [REFUSED]})
    app.cmd_resume()
    out = capsys.readouterr().out
    assert json.dumps(app.discovery.get(key), sort_keys=True) == before
    assert app.progress.get(key) is None, "the form's record was written"
    assert not [t for t in app.taken if t[0] == "tax"]
    assert len([t for t in app.taken if t[2] == "pdf"]) == 3
    assert {v["state"] for v in app.progress.data.values()} == {State.COMPLETED.value}
    assert app.failures == []
    assert app.stats["failed"] == 0 and app.stats["manual_review"] == 0
    assert [p for p, _ in app.routed.asked].count(site.TAX_API) == 1
    assert out.count(TAX_LINE) == 1, out
    assert not said_signed_out(out), out


def test_run_all_ends_saying_the_line_once_and_never_asks_for_another_run(
        tmp_path, monkeypatch, capsys):
    """#305. Running again cannot make Strike list tax forms, and there is
    nothing left to do, so the closing words are the one plain line."""
    StrictDelivery().install(monkeypatch)
    app = make_app(tmp_path, monkeypatch, s_routes())
    app.cmd_run("all")
    out = " ".join(capsys.readouterr().out.split())
    assert "European accounts have no tax section" in out, out
    assert out.count(TAX_LINE) == 1, out
    for words in GENERIC_STOP + OLD_WORDS:
        assert words not in out, out
    assert listing.last(app) == listing.COMPLETE


GENERIC_STOP = ("This run stops here", "Look at the browser window",
                "either of which reads the list first")


def test_a_resume_that_meets_the_refusal_ends_clean(tmp_path, monkeypatch, capsys):
    """For Resume. The refusal is met in this Resume, by the tax forms list
    read again for a form."""
    StrictDelivery().install(monkeypatch)
    _whole_then(tmp_path, monkeypatch)
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, {site.STATEMENTS_API: [LIST],
                                           site.TAX_API: [REFUSED]})
    app.cmd_resume()
    out = " ".join(capsys.readouterr().out.split())
    for words in GENERIC_STOP + OLD_WORDS:
        assert words not in out, out
    assert app.failures == []


def test_a_resume_after_a_run_all_with_no_tax_section_has_nothing_left(
        tmp_path, monkeypatch, capsys):
    """The Run All before it ended clean, so a Resume finds the listing whole
    and everything taken, and asks Strike for nothing."""
    StrictDelivery().install(monkeypatch)
    run = make_app(tmp_path, monkeypatch, s_routes())
    run.cmd_run("all")
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, s_routes())
    app.cmd_resume()
    out = " ".join(capsys.readouterr().out.split())
    for words in GENERIC_STOP + OLD_WORDS:
        assert words not in out, out
    assert app.routed.asked == [], "a Resume with nothing left asked Strike for something"
    assert listing.last(app) == listing.COMPLETE


def test_a_resume_after_a_list_that_stopped_otherwise_keeps_the_core_words(
        tmp_path, monkeypatch, capsys):
    """A refusal is not taken for the cause of a later listing that stopped
    for another reason. That Resume ends as every app's does."""
    refused = make_app(tmp_path, monkeypatch, s_routes())
    refused.cmd_discover(quiet=True)
    refused._tax_unread = True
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
    form is not asked for again and is left as it was. The run ends clean."""
    StrictDelivery().install(monkeypatch)
    key, before = _whole_then(tmp_path, monkeypatch)
    capsys.readouterr()
    app = make_app(tmp_path, monkeypatch, s_routes())
    app.cmd_run("all")
    out = capsys.readouterr().out
    assert json.dumps(app.discovery.get(key), sort_keys=True) == before
    assert app.progress.get(key) is None
    assert not [t for t in app.taken if t[0] == "tax"]
    assert len([v for v in app.progress.data.values() if v["state"] == State.COMPLETED.value]) == 4
    assert listing.last(app) == listing.COMPLETE
    assert [p for p, _ in app.routed.asked].count(site.TAX_API) == 1
    assert out.count(TAX_LINE) == 1, out


@pytest.mark.parametrize("tax", [
    answer(500, type="text/plain"), answer(404), answer(200, type="text/html"),
    answer(200, json={"items": "x"}),
    {"status": 200, "type": "application/json",
     "json": {"items": [FORM], "count": 5}}],
    ids=["500", "404", "html", "unreadable", "stops partway"])
def test_any_other_tax_list_failure_still_stops(tmp_path, monkeypatch, capsys, tax):
    """#305 ends clean for a 403 proven by the statements list and for
    nothing else. Another status, an unreadable answer or a list that stops
    partway stops the listing as before, with its failure file."""
    app = make_app(tmp_path, monkeypatch, s_routes(tax=tax))
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    out = capsys.readouterr().out
    assert listing.last(app) == listing.STOPPED
    assert TAX_LINE not in out, out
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
    assert listing.last(app) == listing.COMPLETE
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
        run.cmd_run("all")
        run.write_run_summary()
    text = capsys.readouterr().out + caplog.text
    _no_secret_anywhere(app, text)
    _no_secret_anywhere(run, text)
    for one in (app, run):
        assert _failure_files(one) == [], "a failure file for a run with no tax section"


def test_nothing_of_the_refusal_reaches_diagnose(tmp_path, monkeypatch, capsys, caplog):
    """Case 21, for Diagnose."""
    monkeypatch.setattr(site, "survey", lambda page, *a, **kw: {"pages": [], "responses": []})
    with caplog.at_level(logging.INFO):
        app = make_app(tmp_path, monkeypatch, s_routes(), real_failure=True)
        app.cmd_diagnose()
    _no_secret_anywhere(app, capsys.readouterr().out + caplog.text)
