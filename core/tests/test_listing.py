"""What a listing notes for Resume, and what Resume does with it.

paperpull_core.listing on its own, with an app that is only an output
folder and a discovery, so each rule can be seen apart from any provider.
Every document app's own Resume, driven through its main after a listing
that stopped, is test_no_resume_is_clean_after_a_list_it_did_not_read.py,
and every receipt app's is
test_no_receipt_resume_is_clean_after_a_list_it_did_not_read.py.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from paperpull_core import listing
from paperpull_core.run_reporting import PREFIX, report_run_result


def _app(tmp_path, known=()):
    return SimpleNamespace(
        paths=SimpleNamespace(last_listing=tmp_path / "out" / "last-listing.json"),
        discovery=SimpleNamespace(data={k: {} for k in known}))


def _said(capsys) -> str:
    return " ".join(capsys.readouterr().out.split())


# -- what a listing notes ---------------------------------------------------------------

def test_a_listing_is_noted_as_stopped_until_it_is_read_whole(tmp_path):
    app = _app(tmp_path)
    assert listing.last(app) == ""
    listing.started(app)
    assert listing.last(app) == listing.STOPPED
    listing.read_whole(app)
    assert listing.last(app) == listing.COMPLETE
    noted = json.loads(app.paths.last_listing.read_text(encoding="utf-8"))
    assert noted["complete"] is True and noted["at"]


def test_a_listing_that_starts_again_is_stopped_again_until_it_ends(tmp_path):
    """A whole listing before it says nothing about the one running now."""
    app = _app(tmp_path)
    listing.started(app)
    listing.read_whole(app)
    listing.started(app)
    assert listing.last(app) == listing.STOPPED


def _noted(app) -> dict:
    return json.loads(app.paths.last_listing.read_text(encoding="utf-8"))


def test_the_period_of_the_last_whole_list_is_kept_through_stops_and_scopes(tmp_path):
    app = _app(tmp_path)
    assert listing.last_period(app) == ""
    listing.started(app)
    listing.covers(app, "one_year")
    assert listing.last_period(app) == "", "a list still being read covers nothing yet"
    listing.read_whole(app)
    assert listing.last_period(app) == "one_year"
    # Two listings that stop, the second after it said a period.
    listing.started(app)
    listing.started(app)
    listing.covers(app, "ten_years")
    assert listing.last(app) == listing.STOPPED and listing.last_period(app) == "one_year"
    # A scoped one read whole says nothing of the whole list.
    app.args = SimpleNamespace(year=2025)
    listing.started(app)
    listing.covers(app, "ten_years")
    listing.read_whole(app)
    assert listing.last(app) == listing.STOPPED and listing.last_period(app) == "one_year"
    app.args = None
    listing.started(app)
    listing.covers(app, "ten_years")
    listing.read_whole(app)
    assert listing.last(app) == listing.COMPLETE and listing.last_period(app) == "ten_years"


def test_an_app_that_says_no_period_notes_none(tmp_path):
    app = _app(tmp_path)
    listing.started(app)
    assert "period" not in _noted(app)
    listing.read_whole(app)
    assert set(_noted(app)) == {"complete", "at", "whole_at"}
    # Nor is an earlier whole list's taken for this one's.
    listing.started(app)
    listing.covers(app, "one_year")
    listing.read_whole(app)
    listing.started(app)
    listing.read_whole(app)
    assert listing.last_period(app) == ""


@pytest.mark.parametrize("body", ["", "not json", "[]", "null", "{}", '{"period": 10}'])
def test_a_period_that_cannot_be_read_is_none(tmp_path, body):
    app = _app(tmp_path)
    app.paths.last_listing.parent.mkdir(parents=True)
    app.paths.last_listing.write_text(body, encoding="utf-8")
    assert listing.last_period(app) == ""


def test_what_a_stopped_listing_means_is_said_once_by_an_app_that_asked_first(tmp_path, capsys):
    app = _app(tmp_path, known=["a"])
    listing.started(app)
    cut_short = listing.before_resume(app)
    assert cut_short is True
    with pytest.raises(SystemExit):
        listing.resume(app, [], None, cut_short=cut_short)
    assert _said(capsys).count("The last run stopped before it read") == 1


@pytest.mark.parametrize("body", ["", "not json", "[]", "null", '{"complete": "yes"}', "{}"])
def test_a_note_that_cannot_be_read_is_no_note(tmp_path, body):
    app = _app(tmp_path)
    app.paths.last_listing.parent.mkdir(parents=True)
    app.paths.last_listing.write_text(body, encoding="utf-8")
    assert listing.last(app) == ""


def test_a_note_that_cannot_be_written_never_stops_the_run(tmp_path):
    """The folder it goes in is a file. The listing carries on, and the
    note before it stays as it was."""
    blocker = tmp_path / "out"
    blocker.write_text("a file where the folder would be", encoding="utf-8")
    app = _app(tmp_path)
    listing.started(app)
    listing.read_whole(app)
    assert listing.last(app) == ""


def test_a_note_never_stops_a_listing_whatever_goes_wrong():
    """An app put together without its output folder, as tests that drive
    one part of an app build it."""
    listing.started(SimpleNamespace())
    listing.read_whole(SimpleNamespace(paths=None))


# -- Resume -------------------------------------------------------------------------------

class Process:
    def __init__(self, app=None, reads_whole=False):
        self.handed = []
        self.app, self.reads_whole = app, reads_whole

    def __call__(self, docs):
        self.handed.append(list(docs))
        if self.reads_whole:
            listing.started(self.app)
            listing.read_whole(self.app)


def test_nothing_listed_and_no_listing_read_whole_stops_at_once(tmp_path, capsys):
    app, process = _app(tmp_path), Process()
    with pytest.raises(SystemExit) as stop:
        listing.resume(app, [], process)
    assert stop.value.code == 0 and process.handed == []
    said = _said(capsys)
    assert "Nothing to resume. No Testco documents have been listed yet" in said
    assert "Run Pilot or Run All" in said
    assert "everything in scope is complete" not in said


def test_nothing_listed_after_a_listing_that_stopped_stops_at_once(tmp_path, capsys):
    app, process = _app(tmp_path), Process()
    listing.started(app)
    with pytest.raises(SystemExit):
        listing.resume(app, [], process, noun="statements")
    assert "No Testco statements have been listed yet" in _said(capsys)


def test_a_whole_list_that_held_nothing_is_a_clean_finish(tmp_path, capsys):
    app = _app(tmp_path)
    listing.started(app)
    listing.read_whole(app)
    listing.resume(app, [], Process())
    assert "Nothing to resume - everything in scope is complete." in _said(capsys)


@pytest.mark.parametrize("noted", ["whole", "never"], ids=["read whole", "an install from before"])
def test_everything_done_from_a_whole_list_is_a_clean_finish(tmp_path, capsys, noted):
    app, process = _app(tmp_path, known=["one"]), Process()
    if noted == "whole":
        listing.started(app)
        listing.read_whole(app)
    listing.resume(app, [], process)
    said = _said(capsys)
    assert "Nothing to resume - everything in scope is complete." in said
    assert "stopped before it read" not in said and process.handed == []


def test_a_limit_can_leave_a_whole_batch_waiting(tmp_path, capsys):
    app, process = _app(tmp_path, known=["one", "two"]), Process()
    app.args = SimpleNamespace(max_docs=-2)
    batch, waiting = listing.resume_batch(app, ["one", "two"])
    listing.resume(app, batch, process, waiting=waiting)
    said = _said(capsys)
    assert process.handed == []
    assert "2 documents left for another run because of the document limit." in said
    assert "everything in scope is complete" not in said


def _next_run(tmp_path, docs, limit=1, **args):
    """One limited Resume of a new run, where nothing gets finished."""
    app = _app(tmp_path)
    app.args = SimpleNamespace(max_docs=limit, **args)
    return listing.resume_batch(app, list(docs))


def test_a_document_that_cannot_finish_does_not_hold_the_limit(tmp_path, capsys):
    """#388. Each new run takes the one that has waited longest."""
    got = [_next_run(tmp_path, ["stuck", "older"])[0] for _ in range(3)]
    assert got == [["stuck"], ["older"], ["stuck"]]
    said = _said(capsys)
    assert "Passed over this time, so that others get a turn: an undated document." in said


def test_a_dry_run_or_an_unlimited_run_takes_no_turn(tmp_path, capsys):
    assert _next_run(tmp_path, ["a", "b"], dry_run=True) == (["a"], 1)
    assert _next_run(tmp_path, ["a", "b"], limit=0) == (["a", "b"], 0)
    assert _next_run(tmp_path, ["a", "b"]) == (["a"], 1)
    assert _next_run(tmp_path, ["a", "b"], limit=None) == (["a", "b"], 0)
    assert "Passed over" not in _said(capsys)


def test_choosing_again_in_the_same_run_gives_the_same_batch(tmp_path):
    """E*TRADE chooses again once it has read its lists again."""
    _next_run(tmp_path, ["a", "b", "c"])
    app = _app(tmp_path)
    app.args = SimpleNamespace(max_docs=1)
    assert listing.resume_batch(app, ["a", "b", "c"])[0] == ["b"]
    assert listing.resume_batch(app, ["a", "b", "c"])[0] == ["b"]
    assert _next_run(tmp_path, ["a", "b", "c"])[0] == ["c"]


def test_a_selector_with_its_own_limit_takes_turns_too(tmp_path, capsys):
    stuck = SimpleNamespace(key="k1", date="2024-02-29", summary="Statement")
    older = SimpleNamespace(key="k2", date="2024-01-31", summary="Statement")

    def run():
        app = _app(tmp_path)
        app.args = SimpleNamespace(max_docs=1)
        app._already_done = lambda d: False
        return listing.resume_batch(
            app, select=lambda pending_for: pending_for([stuck, older])[:1])

    assert run() == ([stuck], 1)
    assert run() == ([older], 1)
    assert "others get a turn: 2024-02-29 Statement." in _said(capsys)


def test_an_app_that_keeps_names_out_of_its_output_is_told_only_a_count(tmp_path, capsys):
    """ottonova's run output holds only counts and fixed words, so a passed
    over settlement is counted, never dated or named (review of #445)."""
    stuck = SimpleNamespace(key="k1", date="2026-05-05", summary="Statement")
    older = SimpleNamespace(key="k2", date="2026-04-04", summary="Correction")

    def run():
        app = _app(tmp_path)
        app.NAMES_IN_RUN_OUTPUT = False
        app.args = SimpleNamespace(max_docs=1)
        app._already_done = lambda d: False
        return listing.resume_batch(
            app, select=lambda pending_for: pending_for([stuck, older])[:1])

    assert run() == ([stuck], 1)
    assert run() == ([older], 1)
    said = _said(capsys)
    assert "others get a turn: 1 document." in said
    for word in ("2026-05-05", "2026-04-04", "Statement", "Correction"):
        assert word not in said


def test_ottonova_keeps_passed_over_settlements_out_of_its_output():
    path = Path(__file__).resolve().parents[2] / "apps" / "ottonova" / "ottonova_docs.py"
    assert "NAMES_IN_RUN_OUTPUT = False" in path.read_text(encoding="utf-8")


def test_the_limit_is_reported_before_processing_can_stop(tmp_path, capsys):
    app = _app(tmp_path, known=["one", "two"])
    app.args = SimpleNamespace(max_docs=1)
    batch, waiting = listing.resume_batch(app, ["one", "two"])

    def stop(docs):
        assert docs == ["one"]
        print("Processing stopped.")
        raise SystemExit(0)

    with pytest.raises(SystemExit):
        listing.resume(app, batch, stop, waiting=waiting)
    said = _said(capsys)
    assert "1 document left for another run" in said
    assert said.index("1 document left for another run") < said.index("Processing stopped.")


def test_everything_known_done_after_a_listing_that_stopped_is_not_finished(tmp_path, capsys):
    app, process = _app(tmp_path, known=["one"]), Process()
    listing.started(app)
    with pytest.raises(SystemExit):
        listing.resume(app, [], process)
    said = _said(capsys)
    assert "The last run stopped before it read Testco's whole list" in said
    assert "Nothing left to resume from the documents listed so far." in said
    assert "This run stops here" in said and process.handed == []
    assert "everything in scope is complete" not in said


def test_what_is_known_is_carried_on_with_and_then_the_run_stops(tmp_path, capsys):
    app, process = _app(tmp_path, known=["one", "two"]), Process()
    listing.started(app)
    with pytest.raises(SystemExit):
        listing.resume(app, ["two"], process)
    assert process.handed == [["two"]]
    said = _said(capsys)
    # Said before anything is taken, and the stop said at the end.
    assert said.index("stopped before it read") < said.index("Resuming: 1 document(s) remaining.")
    assert said.rindex("This run stops here") > said.index("Resuming")


def test_a_resume_that_reads_the_list_whole_itself_finishes_clean(tmp_path, capsys):
    app = _app(tmp_path, known=["one"])
    process = Process(app, reads_whole=True)
    listing.started(app)
    listing.resume(app, ["one"], process)
    assert process.handed == [["one"]]
    assert "This run stops here" not in _said(capsys)


def test_what_is_left_from_a_whole_list_resumes_as_it_always_did(tmp_path, capsys):
    app, process = _app(tmp_path, known=["one"]), Process()
    listing.started(app)
    listing.read_whole(app)
    listing.resume(app, ["one"], process)
    assert process.handed == [["one"]]
    said = _said(capsys)
    assert "Resuming: 1 document(s) remaining." in said and "stopped before" not in said


def test_the_halves_say_first_and_stop_last(tmp_path, capsys):
    """For a Resume that does more than carry on with the list, Anthem's."""
    app = _app(tmp_path, known=["one"])
    listing.started(app)
    assert listing.before_resume(app, "EOBs") is True
    assert "there may be EOBs this app has not seen" in _said(capsys)
    with pytest.raises(SystemExit):
        listing.after_resume(app)
    listing.read_whole(app)
    listing.after_resume(app)
    assert listing.before_resume(app) is False


def test_the_panel_hears_a_run_that_stopped(tmp_path, capsys):
    """Every app writes its result from main's finally, and the stop here is
    the exception in flight there (run_reporting.stopped_early)."""
    app = _app(tmp_path)
    with pytest.raises(SystemExit):
        try:
            listing.resume(app, [], Process())
        finally:
            report_run_result({"new_files": []})
    out = capsys.readouterr().out
    assert json.loads(out.split(PREFIX, 1)[1].splitlines()[0])["stopped"] == 1


def _summary(stop):
    """The result line and the words a run summary says on the way out on
    `stop`, as main's finally writes them."""
    with pytest.raises(SystemExit):
        try:
            raise stop
        finally:
            report_run_result({"new_files": []})


def _result_and_said(capsys):
    out = capsys.readouterr().out
    return json.loads(out.split(PREFIX, 1)[1].splitlines()[0]), " ".join(out.split(PREFIX, 1)[0].split())


@pytest.mark.parametrize("known", [[], ["one"]], ids=["nothing listed", "everything known done"])
def test_a_resume_with_nothing_more_to_carry_on_with_says_only_a_listing_can(tmp_path, capsys, known):
    """Chase's Continue went round and round (#124). The stop said to run
    Pilot or Run All, the summary under it said Resume carries on, and the
    panel offered Continue again. The stop is one of its own, the summary
    says so, and its words no longer send the person to Resume."""
    app = _app(tmp_path, known=known)
    listing.started(app)
    with pytest.raises(listing.ListNotRead) as stop:
        listing.resume(app, [], Process())
    assert stop.value.code == 0 and stop.value.whole_run == "Pilot or Run All"
    capsys.readouterr()
    _summary(stop.value)
    result, said = _result_and_said(capsys)
    assert result["stopped"] == 1 and result["list_not_read"] == 1
    assert "Resume carries on" not in said
    assert "Resume would only stop here again, so run Pilot or Run All" in said


def test_a_resume_that_carries_on_and_then_stops_says_only_a_listing_can(tmp_path, capsys):
    app, process = _app(tmp_path, known=["one", "two"]), Process()
    listing.started(app)
    with pytest.raises(listing.ListNotRead) as stop:
        listing.resume(app, ["two"], process)
    assert process.handed == [["two"]]
    capsys.readouterr()
    _summary(stop.value)
    result, said = _result_and_said(capsys)
    assert result["stopped"] == 1 and result["list_not_read"] == 1
    assert "Resume would only stop here again" in said and "Resume carries on" not in said


def test_a_scoped_resume_is_told_to_run_with_no_dates(tmp_path, capsys):
    app = _app(tmp_path, known=["one"])
    _run(app, ("year", 2026), whole=False)
    with pytest.raises(listing.ListNotRead) as stop:
        listing.after_resume(app)
    assert stop.value.whole_run == "Pilot or Run All with no year or dates set"
    capsys.readouterr()
    _summary(stop.value)
    _result, said = _result_and_said(capsys)
    assert "so run Pilot or Run All with no year or dates set, either of which" in said


@pytest.mark.parametrize("scope,whole_run", [
    (None, "Pilot or Run All"), (("year", 2026), "Pilot or Run All with no year or dates set")])
def test_a_list_read_again_that_stops_says_only_a_listing_can(tmp_path, capsys, scope, whole_run):
    """A list read again for one document that stopped would stop the same
    way for a Resume's first document, so the stop leaves the listing
    unfinished and says only a run that lists carries on."""
    app = _app(tmp_path, known=["one", "two"])
    app.args = SimpleNamespace(**dict([scope])) if scope else SimpleNamespace()
    listing.started(app)
    listing.read_whole(app)
    saved = []
    app.progress = SimpleNamespace(save=lambda **kw: saved.append(kw))
    with pytest.raises(listing.ListNotRead) as stop:
        listing.read_again_stopped(app, "The bill list could not be read again, so this run stops here.")
    assert stop.value.code == 0 and stop.value.whole_run == whole_run
    assert saved == [{"backup": True}]
    assert listing.last(app) == listing.STOPPED
    said = _said(capsys)
    assert said.startswith("!! The bill list could not be read again")
    assert "then run %s, either of which reads the list first." % whole_run in said
    _summary(stop.value)
    result, said = _result_and_said(capsys)
    assert result["stopped"] == 1 and result["list_not_read"] == 1
    assert "Resume carries on" not in said


def test_a_list_read_again_that_stops_after_the_app_said_why_says_only_what_to_run(
        tmp_path, capsys):
    """PayPal, Bank of America and NetBenefits say in their own lines why
    their list did not come, so the stop adds only what to run."""
    app = _app(tmp_path, known=["one"])
    app.args = SimpleNamespace()
    app.progress = SimpleNamespace(save=lambda **kw: None)
    listing.started(app)
    listing.read_whole(app)
    with pytest.raises(listing.ListNotRead) as stop:
        listing.read_again_stopped(app)
    assert stop.value.whole_run == "Pilot or Run All"
    assert listing.last(app) == listing.STOPPED
    said = capsys.readouterr().out
    assert "!!" not in said
    assert " ".join(said.split()) == ("Everything saved so far is kept. Look at the browser "
                                      "window, then run Pilot or Run All, either of which "
                                      "reads the list first.")


def test_any_other_stop_is_still_continued(capsys):
    """A sign-in or a page that would not open leaves on a SystemExit of its
    own, and Resume carries on from there as it always did."""
    _summary(SystemExit(0))
    result, said = _result_and_said(capsys)
    assert result["stopped"] == 1 and "list_not_read" not in result
    assert "Resume carries on from where it stopped" in said


def test_a_run_that_finishes_sends_no_list_not_read(capsys):
    report_run_result({"new_files": []})
    result, _said_ = _result_and_said(capsys)
    assert result["stopped"] == 0 and "list_not_read" not in result


# -- a receipt app's Resume, which reads the list again ----------------------------------

def test_a_receipt_resume_reads_the_list_again_after_a_listing_that_stopped(tmp_path, capsys):
    app = _app(tmp_path, known=["one"])
    listing.started(app)
    assert listing.read_again_first(app) is True
    said = _said(capsys)
    assert "The last run did not read Testco's whole list, so Resume reads it" in said
    assert "have been listed yet" not in said


def test_a_receipt_resume_reads_a_list_that_stopped_before_it_found_anything(tmp_path, capsys):
    """Nothing is known, but a listing began and stopped, so the list is
    read, where a new install says that nothing has been listed."""
    app = _app(tmp_path)
    listing.started(app)
    assert listing.read_again_first(app) is True
    assert "have been listed yet" not in _said(capsys)


def test_a_receipt_resume_with_nothing_ever_listed_stops_at_once(tmp_path, capsys):
    app = _app(tmp_path)
    with pytest.raises(listing.ListNotRead) as stop:
        listing.read_again_first(app)
    assert stop.value.code == 0
    said = _said(capsys)
    assert "Nothing to resume. No Testco purchases have been listed yet" in said
    assert "Run Pilot or Run All" in said


def test_a_name_that_already_owns_is_not_given_a_second_owner(tmp_path, capsys, monkeypatch):
    """Lowe's list, never Lowe's's list."""
    monkeypatch.setattr(listing, "spec", lambda: SimpleNamespace(provider="Lowe's"))
    app = _app(tmp_path)
    with pytest.raises(SystemExit):
        listing.read_again_first(app)
    listing.started(app)
    listing.read_again_first(app)
    said = _said(capsys)
    assert "no run has read Lowe's list to its end" in said
    assert "did not read Lowe's whole list" in said and "'s's" not in said


@pytest.mark.parametrize("known, noted", [([], "whole"), (["one"], "whole"), (["one"], "never")],
                         ids=["a whole list that held nothing", "a whole list",
                              "an install from before"])
def test_a_receipt_resume_after_a_whole_list_carries_on(tmp_path, capsys, known, noted):
    app = _app(tmp_path, known=known)
    if noted == "whole":
        listing.started(app)
        listing.read_whole(app)
    assert listing.read_again_first(app) is False
    assert _said(capsys) == ""


# -- the mark six receipt apps kept before the note ----------------------------------------

def _old_mark(app):
    mark = app.paths.last_listing.with_name(".discovery-unfinished")
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text("2026-01-20T10:00:00", encoding="utf-8")
    return mark


def test_an_old_mark_and_no_note_is_a_listing_that_stopped(tmp_path):
    """An install whose Discover stopped under a version from before the
    note. Its first Resume reads the list again, as that version's did."""
    app = _app(tmp_path, known=["one"])
    _old_mark(app)
    assert listing.last(app) == listing.STOPPED
    assert listing.read_again_first(app) is True


def test_a_note_says_more_than_an_old_mark(tmp_path):
    app = _app(tmp_path)
    _old_mark(app)
    app.paths.last_listing.write_text('{"complete": true, "at": "2026-01-21T10:00:00"}',
                                      encoding="utf-8")
    assert listing.last(app) == listing.COMPLETE


def test_the_old_mark_goes_once_a_listing_is_noted(tmp_path):
    app = _app(tmp_path)
    mark = _old_mark(app)
    listing.started(app)
    assert not mark.exists()
    listing.read_whole(app)
    assert listing.last(app) == listing.COMPLETE


def test_the_old_mark_stays_when_the_note_cannot_be_written(tmp_path, monkeypatch):
    """The note could not say what the mark said, so the mark still says it."""
    app = _app(tmp_path)
    mark = _old_mark(app)

    def refuse(*_a, **_kw):
        raise OSError("the disk is full")
    monkeypatch.setattr(listing, "atomic_write_json", refuse)
    listing.started(app)
    assert mark.exists() and listing.last(app) == listing.STOPPED


# -- a run scoped to part of the history ----------------------------------------------------

def _run(app, scope=None, whole=True):
    """One listing, scoped as asked (a flag and its value) or not, read to
    its end or stopped on the way."""
    flags = {"year": None, "start_date": None, "end_date": None}
    if scope:
        flags[scope[0]] = scope[1]
    app.args = SimpleNamespace(**flags)
    listing.started(app)
    if whole:
        listing.read_whole(app)


SCOPES = [("year", 2026), ("start_date", "2026-01-01"), ("end_date", "2025-12-31")]


@pytest.mark.parametrize("scope", SCOPES, ids=[s[0] for s in SCOPES])
def test_a_scoped_listing_leaves_a_list_that_stopped_unfinished(tmp_path, scope):
    """The rest of the history is still unread after a scoped listing, so
    Resume still reads it."""
    app = _app(tmp_path, known=["one"])
    _run(app, whole=False)
    _run(app, scope)
    assert listing.last(app) == listing.STOPPED
    _run(app, scope)
    assert listing.last(app) == listing.STOPPED
    _run(app)
    assert listing.last(app) == listing.COMPLETE


@pytest.mark.parametrize("scope", SCOPES, ids=[s[0] for s in SCOPES])
def test_a_scoped_listing_leaves_a_whole_list_whole(tmp_path, scope):
    """Someone who always sets a scope is never asked to read the list again."""
    app = _app(tmp_path, known=["one"])
    _run(app)
    _run(app, scope)
    assert listing.last(app) == listing.COMPLETE
    assert listing.read_again_first(app) is False


def test_a_scoped_listing_that_stops_is_a_listing_that_stopped(tmp_path):
    app = _app(tmp_path, known=["one"])
    _run(app)
    _run(app, ("year", 2026), whole=False)
    assert listing.last(app) == listing.STOPPED


@pytest.mark.parametrize("first", ["whole", "stopped"])
def test_a_scoped_listing_after_a_scoped_one_that_stopped_puts_back_the_whole_list_s_word(
        tmp_path, first):
    """Someone who keeps a scope set. One scoped run stopped partway and the
    next read its part to the end, which leaves the rest of the history as
    the last unscoped run left it, not stopped for good (review)."""
    app = _app(tmp_path, known=["one"])
    _run(app, whole=(first == "whole"))
    _run(app, ("year", 2026), whole=False)
    assert listing.last(app) == listing.STOPPED
    _run(app, ("year", 2026), whole=False)
    _run(app, ("year", 2026))
    assert listing.last(app) == (listing.COMPLETE if first == "whole" else listing.STOPPED)


def test_a_scoped_end_puts_back_only_what_its_own_start_kept(tmp_path, monkeypatch):
    """The start of a scoped listing could not be noted, so the note on disk
    is an older listing's, and what it kept from before is not this one's
    to put back (review)."""
    app = _app(tmp_path, known=["one"])
    _run(app, whole=False)
    real = listing.atomic_write_json

    def refuse_once(*a, **kw):
        monkeypatch.setattr(listing, "atomic_write_json", real)
        raise OSError("the file is in use")
    monkeypatch.setattr(listing, "atomic_write_json", refuse_once)
    _run(app, ("year", 2026))
    assert listing.last(app) == listing.STOPPED


def test_a_scoped_run_is_told_how_to_read_the_whole_list(tmp_path, capsys):
    """Run Pilot or Run All alone would read the same part again while the
    scope stays set."""
    app = _app(tmp_path, known=["one"])
    _run(app, ("year", 2026), whole=False)
    with pytest.raises(SystemExit):
        listing.after_resume(app)
    assert listing.read_again_first(app) is True
    said = _said(capsys)
    assert said.count("with no year or dates set") == 2, said
    app.args = SimpleNamespace(year=None, start_date=None, end_date=None)
    listing.read_again_first(app)
    assert "with no year or dates set" not in _said(capsys)


def test_a_scoped_listing_on_a_new_install_leaves_no_note(tmp_path):
    """Nothing was noted before it, and its part says nothing about the
    rest, so there is still nothing noted."""
    app = _app(tmp_path, known=["one"])
    _run(app, ("year", 2026))
    assert listing.last(app) == "" and not app.paths.last_listing.exists()


def test_a_scoped_listing_keeps_the_old_mark_s_word(tmp_path):
    """An install whose listing stopped under a version from before the note.
    A scoped listing ends noted as stopped, and the mark is gone."""
    app = _app(tmp_path, known=["one"])
    mark = _old_mark(app)
    _run(app, ("year", 2026))
    assert listing.last(app) == listing.STOPPED and not mark.exists()


def test_a_scoped_end_with_no_start_noted_leaves_the_note_alone(tmp_path):
    """A note from before a listing kept what it said before, which only
    started() writes, so there is nothing to put back."""
    app = _app(tmp_path, known=["one"])
    app.paths.last_listing.parent.mkdir(parents=True)
    app.paths.last_listing.write_text('{"complete": false, "at": "2026-01-20T10:00:00"}',
                                      encoding="utf-8")
    app.args = SimpleNamespace(year=2026, start_date=None, end_date=None)
    listing.read_whole(app)
    assert listing.last(app) == listing.STOPPED


def test_an_app_without_its_arguments_reads_whole(tmp_path):
    """As tests that build one part of an app make it."""
    app = _app(tmp_path)
    listing.started(app)
    listing.read_whole(app)
    assert listing.last(app) == listing.COMPLETE


# -- when the whole list was last read (#148) ---------------------------------------------

@pytest.fixture()
def clock(monkeypatch):
    """now_iso as a clock that moves a day on each time it is read."""
    days = iter(range(1, 100))
    monkeypatch.setattr(listing, "now_iso", lambda: "2031-03-%02dT09:00:00" % next(days))


def _note(app) -> dict:
    return json.loads(app.paths.last_listing.read_text(encoding="utf-8"))


def test_a_whole_listing_is_when_the_list_was_last_read(tmp_path, clock):
    app = _app(tmp_path, known=["one"])
    _run(app)
    assert listing.whole_at(_note(app)) == "2031-03-02T09:00:00"


@pytest.mark.parametrize("scope", [None, *SCOPES], ids=["whole", *[s[0] for s in SCOPES]])
def test_a_listing_that_stops_keeps_when_the_list_was_last_read(tmp_path, clock, scope):
    app = _app(tmp_path, known=["one"])
    _run(app)
    _run(app, scope, whole=False)
    assert listing.last(app) == listing.STOPPED
    assert listing.whole_at(_note(app)) == "2031-03-02T09:00:00"


@pytest.mark.parametrize("scope", SCOPES, ids=[s[0] for s in SCOPES])
def test_a_scoped_listing_is_no_reading_of_the_whole_list(tmp_path, clock, scope):
    """A part of the history read whole says nothing about the rest."""
    app = _app(tmp_path, known=["one"])
    _run(app)
    _run(app, scope)
    _run(app, scope, whole=False)
    _run(app, scope)
    assert listing.last(app) == listing.COMPLETE
    assert listing.whole_at(_note(app)) == "2031-03-02T09:00:00"
    _run(app)
    assert listing.whole_at(_note(app)) == "2031-03-09T09:00:00"


def test_a_list_never_read_whole_was_never_checked(tmp_path, clock):
    app = _app(tmp_path, known=["one"])
    _run(app, whole=False)
    _run(app, ("year", 2026))
    assert listing.whole_at(_note(app)) is None


def test_everything_done_from_a_whole_list_leaves_when_it_was_read(tmp_path, clock, capsys):
    """A Continue with nothing left to take reads no list, so it is no check."""
    app = _app(tmp_path, known=["one"])
    _run(app)
    before = app.paths.last_listing.read_text(encoding="utf-8")
    listing.resume(app, [], Process(app))
    assert app.paths.last_listing.read_text(encoding="utf-8") == before


@pytest.mark.parametrize("note, read", [
    ({"complete": True, "at": "2031-01-05T08:00:00"}, "2031-01-05T08:00:00"),
    ({"complete": False, "at": "2031-01-05T08:00:00"}, None),
    ({"complete": True, "at": "2031-01-05T08:00:00", "whole_at": None}, None),
    ({"complete": False, "at": "2031-02-05T08:00:00", "whole_at": "2031-01-05T08:00:00"},
     "2031-01-05T08:00:00"),
    ({"complete": True, "at": 7}, None),
    ({}, None),
    ([], None),
], ids=["older whole", "older stopped", "never whole", "stopped after one", "not a time", "empty",
        "not a note"])
def test_a_note_is_read_for_when_the_list_was_last_read(note, read):
    assert listing.whole_at(note) == read

