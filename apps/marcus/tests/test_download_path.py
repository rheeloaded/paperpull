"""Marcus's real download path, run end to end without a browser.

An app whose tests never run process(), download_one() and
_deliver_statement() can pass deliver() a keyword it does not take and
fail every statement before anything is pressed. This runs them, with the
page and the site layer stubbed and the capture replaced by
paperpull_core.testkit, which holds every call to deliver's real
signature. Every value here is invented.
"""
import dataclasses
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import marcus_docs as app_mod
import marcus_site as site
import pytest

from paperpull_core import delivery, identity
from paperpull_core.journal import Journal
from paperpull_core.testkit import StrictDelivery


class _Store:
    def get(self, *a, **kw):
        return None

    def update(self, *a, **kw):
        pass

    def append_rows(self, *a, **kw):
        pass


class _Paths:
    def __init__(self, root):
        self.root, self.manual_review = root, root / "review"

    def folder_for(self, *a):
        return self.root


def _app(tmp_path, monkeypatch):
    app = object.__new__(app_mod.App)
    app.config = {"max_path_length": 240, "min_pdf_bytes": 2000,
                  "refuse_wrong_documents": True}  # so strict is seen passed on
    app.paths = _Paths(tmp_path)
    app.stats = defaultdict(int, new_files=[], dates=[])
    app.progress = app.index_csv = _Store()
    # The list as discovery left it, the account's three statements and
    # another account's of the newest day.
    app.discovery = _Store()
    app.discovery.data = {d.key: d.to_dict() for d in _docs() + [_other()]}
    app._journal = Journal()
    failures, asked = [], []
    app.page = lambda: object()
    app.check_session = lambda page: None
    # The tab here is a stand-in with no address, so the check that it is
    # on the provider's own site (tabs.on_its_site) is stood in for too.
    app._on_its_site = lambda: app.page()
    app._delay = lambda *a, **kw: None
    app._already_done = lambda doc: False
    app.write_failure = lambda *a, **kw: failures.append(a)
    monkeypatch.setattr(site, "goto_documents", lambda page: True)

    def statement_request(page, date, account=""):
        asked.append((date, account))
        return delivery.DocumentRequest(trigger=lambda: None)
    monkeypatch.setattr(site, "statement_request", statement_request)
    return app, failures, asked


def _told(monkeypatch, outcome):
    """The capture stood in for answers with this check's `outcome`, as
    the real one does once it has read the statement's text."""
    stand_in = delivery.deliver
    found = ("date",) if outcome == identity.VERIFIED else ()

    def deliver(*a, **kw):
        got = stand_in(*a, **kw)
        return dataclasses.replace(
            got, verdict=identity.Verdict(outcome, ("date", "label"), found, 400))
    monkeypatch.setattr(delivery, "deliver", deliver)
    # And the second check, against the account's own either side, which
    # reads the saved file's text the stand-in never wrote.
    monkeypatch.setattr(app_mod.identity, "distinguish", lambda path, expect, others=(), **kw:
                        identity.Verdict(outcome, ("date",), found, 400))


def _other():
    return app_mod.Document(title="Online Savings Statement", category="Statement",
                            summary="Online Savings Statement x2222",
                            date="2026-03-01", account="x2222")


def _docs():
    return [app_mod.Document(title="Online Savings Statement",
                             category="Statement",
                             summary="Online Savings Statement x1111",
                             date=d, account="x1111")
            for d in ("2026-03-01", "2026-02-01", "2026-01-01")]


def test_a_run_reaches_the_capture_with_arguments_it_accepts(
        tmp_path, monkeypatch):
    spy = StrictDelivery().install(monkeypatch)
    _told(monkeypatch, identity.VERIFIED)
    app, failures, asked = _app(tmp_path, monkeypatch)
    app.process(_docs())
    assert [c.name for c in spy.calls] == ["deliver"] * 3
    assert app.stats["failed"] == 0, "a call the capture refused"
    assert len(app.stats["new_files"]) == 3 and not failures
    assert asked == [("2026-03-01", "x1111"), ("2026-02-01", "x1111"),
                     ("2026-01-01", "x1111")]
    first = spy.calls[0].arguments
    assert [r.label for r in first["rivals"]] == ["2222"], (
        "delivery was not handed the other account's statement of the day")
    assert first["strict"] is True
    assert first["settle_ms"] == 45000


def test_a_saved_statement_is_named_for_its_account(tmp_path, monkeypatch):
    StrictDelivery().install(monkeypatch)
    _told(monkeypatch, identity.VERIFIED)
    app, _, _ = _app(tmp_path, monkeypatch)
    app.process(_docs()[:1])
    assert [Path(p).name for p in app.stats["new_files"]] == [
        "2026-03-01 Marcus Online Savings Statement X1111.pdf"]


def test_nothing_arriving_is_a_capture_failure_and_is_not_pressed_again(
        tmp_path, monkeypatch):
    spy = StrictDelivery(outcome=delivery.NOTHING).install(monkeypatch)
    app, failures, asked = _app(tmp_path, monkeypatch)
    app.process(_docs()[:1])
    assert len(spy.calls) == 1, "the statement was pressed more than once"
    assert len(asked) == 1
    assert app.stats["failed"] == 1
    assert app.stats["manual_review"] == 0 and failures
    assert not app.stats["new_files"]


def test_a_wrong_document_goes_to_manual_review_and_is_not_saved(
        tmp_path, monkeypatch):
    spy = StrictDelivery(outcome=delivery.WRONG).install(monkeypatch)
    app, failures, _ = _app(tmp_path, monkeypatch)
    app.process(_docs()[:1])
    assert len(spy.calls) == 1
    assert app.stats["manual_review"] == 1 and failures
    assert not app.stats["new_files"]


def test_a_row_recorded_from_the_page_keeps_its_account(tmp_path, monkeypatch):
    """Two accounts' statements of one day are two records and two names."""
    app, _, _ = _app(tmp_path, monkeypatch)
    kept = {}

    class _Discovery:
        def get(self, key):
            return kept.get(key)

        def update(self, key, rec, save=True):
            kept.setdefault(key, {}).update(rec)
    app.discovery = _Discovery()
    app.rules = app_mod.doc_types.load_rules()
    app.args = type("A", (), {"start_date": None})()
    for account in ("x1111", "x2222"):
        raw = site.RawDoc(title="Online Savings Statement", account=account,
                          date_text="2026-01-01", kind="statement")
        assert app._record_rawdoc(raw, site.DOCUMENTS_URL) == 1
    assert len(kept) == 2
    assert sorted(r["summary"] for r in kept.values()) == [
        "Online Savings Statement x1111", "Online Savings Statement x2222"]


@pytest.mark.parametrize("outcome", [identity.UNREADABLE, identity.UNCHECKED,
                                     identity.REFUSED, None])
def test_a_statement_not_verified_is_kept_for_review_and_never_filed(
        tmp_path, monkeypatch, outcome):
    """A statement with no text to read, one that could not be told apart
    from another and one that reads as another's are each kept in Manual
    Review, never filed under the name of the statement it was listed as
    and never counted as saved. The press is not made again."""
    spy = StrictDelivery().install(monkeypatch)
    if outcome is not None:
        _told(monkeypatch, outcome)
    app, failures, _ = _app(tmp_path, monkeypatch)
    recorded = []
    app._record = lambda doc, state, notes="": recorded.append(state)
    app._write_row = lambda *a, **kw: None
    app.process(_docs()[:1])
    assert len(spy.calls) == 1
    assert not app.stats["new_files"], "it was filed as checked"
    assert app.stats["manual_review"] == 1 and failures
    assert recorded[-1] == app_mod.State.NEEDS_MANUAL_REVIEW
    assert not list(tmp_path.glob("*.pdf")), "a copy was left under its name"
    assert len(list((tmp_path / "review").glob("*.pdf"))) == 1


def test_the_two_kinds_of_rival_are_kept_apart(tmp_path, monkeypatch):
    """Another account's statement of the day differs by its digits, the
    account's own either side by their period, and they are two groups."""
    app, _, _ = _app(tmp_path, monkeypatch)
    same_day, near = app._rivals(_docs()[1])                 # 2026-02-01
    assert same_day == []
    assert sorted(r.date for r in near) == ["2025-12-31", "2026-02-28"]
    assert {r.label for r in near} == {"1111"}
    same_day, near = app._rivals(_docs()[0])                 # 2026-03-01
    assert [(r.date, r.label) for r in same_day] == [("2026-02-28", "2222")]
    assert [r.date for r in near] == ["2026-01-31"]


def test_a_statement_the_second_check_refuses_is_kept_for_review(
        tmp_path, monkeypatch):
    """Verified against the other account's of its day, and then read as
    its own account's of the month before. It is not filed."""
    StrictDelivery().install(monkeypatch)
    _told(monkeypatch, identity.VERIFIED)
    asked = []

    def distinguish(path, expect, others=(), **kw):
        asked.append(sorted(o.date for o in others))
        return identity.Verdict(identity.REFUSED, ("date",), (), 400)
    monkeypatch.setattr(app_mod.identity, "distinguish", distinguish)
    app, failures, _ = _app(tmp_path, monkeypatch)
    recorded = []
    app._record = lambda doc, state, notes="": recorded.append(state)
    app._write_row = lambda *a, **kw: None
    app.process(_docs()[:1])
    assert asked == [["2026-01-31"]]
    assert recorded[-1] == app_mod.State.NEEDS_MANUAL_REVIEW
    assert not app.stats["new_files"] and failures
