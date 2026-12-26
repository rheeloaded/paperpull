"""PayPal's business download path, run end to end without a browser.

0.34.0 passed deliver() a keyword it did not take, and every document four
apps asked for failed before anything was pressed, with every handover test
passing, because none of them ran process() or download_one(). This runs
both for business statements, with the page and the site layer stood in
for and the capture replaced by paperpull_core.testkit, which holds every
call to deliver's and place's real signatures.
"""
import errno
import os
import sys
from collections import defaultdict
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import paypal_docs as app_mod
import paypal_site as site
from paperpull_core import delivery, identity, shared_folder
from paperpull_core.journal import Journal
from paperpull_core.testkit import StrictDelivery, sample_pdf

DAYS = [("2031-08-01", "2031-08-31"), ("2031-07-01", "2031-07-31"), ("2031-06-01", "2031-06-30")]


class _Store:
    def __init__(self, data=None):
        self.data = data or {}
        self.written = {}

    def get(self, key, default=None):
        return self.data.get(key, default)

    def update(self, key, value, *a, **kw):
        self.written.setdefault(key, {}).update(value)

    def append_rows(self, *a, **kw):
        pass


class _Paths:
    def __init__(self, root):
        self.root, self.manual_review = root, root / "review"
        self.manual_review.mkdir()

    def folder_for(self, *a):
        return self.root


class Checked(StrictDelivery):
    """The stand-in, with a delivery that says the statement named its days,
    as the real one says once it has read the file."""

    def _fake(self, name):
        fake = super()._fake(name)

        def checked(*args, **kwargs):
            got = fake(*args, **kwargs)
            return delivery.Delivery(got.outcome, got.mechanism,
                                     identity.Verdict(identity.VERIFIED, ("date",), ("date",)))
        checked.__name__ = name
        return checked


class Refused(StrictDelivery):
    """The stand-in, with a delivery that says the statement named other
    days than it was listed under, as the real one says of one it placed
    when it is not strict. `checked` is what it had of its own to check."""

    def __init__(self, *a, checked=("date", "start"), **kw):
        super().__init__(*a, **kw)
        self.checked = tuple(checked)

    def _fake(self, name):
        fake = super()._fake(name)

        def refused(*args, **kwargs):
            got = fake(*args, **kwargs)
            return delivery.Delivery(got.outcome, got.mechanism,
                                     identity.Verdict(identity.REFUSED, self.checked, ()))
        refused.__name__ = name
        return refused


def _docs():
    out = []
    for first, last in DAYS:
        ref = site.Period(start=first, end=last)
        out.append(app_mod.Document(title=ref.title(), category="Statement",
                                    summary="Monthly Statement", date=last, href=ref.href()))
    return out


def _app(tmp_path, monkeypatch, handed=None):
    app = object.__new__(app_mod.App)
    app.config = {"max_path_length": 240, "min_pdf_bytes": 2000}
    app.paths = _Paths(tmp_path)
    app.stats = defaultdict(int, new_files=[], dates=[])
    app.progress = app.index_csv = _Store()
    app.discovery = _Store({d.key: d.to_dict() for d in _docs()})
    app._journal = Journal()
    app._dl_dir = None
    app._business = False
    app._reports = None
    app._unlisted = None
    app._listing_cut_short = False
    failures = []
    app.page = lambda: object()
    app.check_session = lambda page: None
    # The tab here is a stand-in with no address, so the check that it is
    # on the provider's own site (tabs.on_its_site) is stood in for too.
    app._on_its_site = lambda: app.page()
    app._delay = lambda *a, **kw: None
    app._already_done = lambda doc: False
    app.write_failure = lambda *a, **kw: failures.append(a)
    view = site.Reports(None)
    rows = [{"duration": f"{first} to {last}", "fileFormat": "PDF", "reportStatus": "Ready"}
            for first, last in DAYS]
    view.take([(200, [{"reports": rows, "hasMore": False}])])
    view.verified = True
    view.require_load = lambda tab: None
    app._business_view = lambda page: view
    pressed = []

    def request(page, ref, view, rivals=()):
        pressed.append(ref)
        return (site.ReportRequest(trigger=lambda: None, expect=ref.identity(),
                                   rivals=tuple(rivals), close_new_tabs=True), "")
    monkeypatch.setattr(site, "statement_request", request)
    monkeypatch.setattr(site, "taken_from_the_page", lambda page, out: handed)
    return app, failures, pressed


def test_a_run_reaches_the_capture_with_arguments_it_accepts(tmp_path, monkeypatch):
    spy = Checked().install(monkeypatch)
    app, failures, pressed = _app(tmp_path, monkeypatch)
    app.process(_docs())
    assert [c.name for c in spy.calls] == ["deliver"] * 3
    assert app.stats["failed"] == 0, "a call the capture refused"
    assert len(app.stats["new_files"]) == 3 and not failures
    first = spy.calls[0].arguments
    assert first["rivals"], "the rows it could be confused with never arrived"
    assert first["strict"] is False, "a refusal would destroy a statement the check got wrong"
    assert first["settle_ms"] == site.BUSINESS_SETTLE_MS
    assert first["is_safe_url"] is site.is_safe_url
    assert first["request"].close_new_tabs is True
    assert [ref.end for ref in pressed] == [last for _first, last in DAYS]


def test_a_statement_whose_days_were_not_checked_goes_to_review_not_the_archive(
        tmp_path, monkeypatch):
    """The stand-in's delivery says nothing of the file's days, the way a
    scan or a statement known only by the day it was made comes back."""
    StrictDelivery().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    app.process(_docs()[:1])
    assert app.stats["manual_review"] == 1 and not app.stats["new_files"]
    assert not list(tmp_path.glob("*.pdf"))
    assert len(list((tmp_path / "review").glob("*.pdf"))) == 1


def test_nothing_arriving_is_a_capture_failure_not_a_crash(tmp_path, monkeypatch):
    spy = StrictDelivery(outcome=delivery.NOTHING).install(monkeypatch)
    app, failures, _pressed = _app(tmp_path, monkeypatch)
    app.process(_docs()[:1])
    assert [c.name for c in spy.calls] == ["deliver"]
    assert app.stats["failed"] == 1
    assert app.stats["manual_review"] == 0 and failures


def test_what_the_page_saved_is_placed_through_the_same_check(tmp_path, monkeypatch):
    """No download came, and the page's own blob or address had the
    statement. It is staged and checked the same way, by place."""
    spy = StrictDelivery(outcome=delivery.NOTHING).install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch, handed=sample_pdf())
    app.process(_docs()[:1])
    assert [c.name for c in spy.calls] == ["deliver", "place"]
    placed = spy.calls[1].arguments
    assert placed["strict"] is False and placed["expect"] == site.Period(*DAYS[0]).identity()
    assert placed["data"][:5] == b"%PDF-"


def test_with_refuse_wrong_documents_set_a_refused_statement_is_destroyed_by_the_app(
        tmp_path, monkeypatch, capsys):
    """The delivery is never strict, so it never destroys one itself, and
    the app destroys a refused statement that had a day of its own to be
    checked by."""
    spy = Refused().install(monkeypatch)
    app, failures, _pressed = _app(tmp_path, monkeypatch)
    app.config["refuse_wrong_documents"] = True
    app.process(_docs()[:1])
    # The reason it names is the one the census writes through the failure
    # file and reads back whole (#305).
    assert ("save the document", "the statement does not name the days it was listed under") \
        in [tuple(f[:2]) for f in failures]
    assert spy.calls[0].arguments["strict"] is False
    assert not list(tmp_path.glob("*.pdf")) and not list((tmp_path / "review").glob("*.pdf"))
    assert app.stats["wrong_document"] == 1 and app.stats["manual_review"] == 1
    assert "The file was destroyed" in " ".join(capsys.readouterr().out.split())


def test_a_refused_statement_with_nothing_of_its_own_checked_is_never_destroyed(
        tmp_path, monkeypatch, capsys):
    """Its first and last day were both other statements' days too, so
    nothing of its own was there to count and nothing says it is not this
    one. With refuse_wrong_documents set it was destroyed. It waits in
    Manual Review."""
    Refused(checked=()).install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    app.config["refuse_wrong_documents"] = True
    app.process(_docs()[:1])
    assert not list(tmp_path.glob("*.pdf")), "it was filed in the archive"
    assert len(list((tmp_path / "review").glob("*.pdf"))) == 1
    assert app.stats["wrong_document"] == 0 and app.stats["manual_review"] == 1
    said = " ".join(capsys.readouterr().out.split())
    assert "destroyed" not in said and "put in Manual Review" in said


def test_a_refused_statement_that_cannot_be_destroyed_goes_to_review(tmp_path, monkeypatch):
    Refused().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    app.config["refuse_wrong_documents"] = True
    real = Path.unlink

    def held(self, *a, **kw):
        if self.parent == tmp_path and self.suffix == ".pdf":
            raise OSError("held by another program")
        return real(self, *a, **kw)
    monkeypatch.setattr(Path, "unlink", held)
    app.process(_docs()[:1])
    assert not list(tmp_path.glob("*.pdf")), "left in the archive under its name"
    assert len(list((tmp_path / "review").glob("*.pdf"))) == 1
    assert app.stats["wrong_document"] == 0 and app.stats["manual_review"] == 1


def test_a_statement_naming_other_days_goes_to_review_with_a_note_saying_so(
        tmp_path, monkeypatch, capsys):
    spy = Refused().install(monkeypatch)
    app, failures, _pressed = _app(tmp_path, monkeypatch)
    app.process(_docs()[:1])
    assert spy.calls[0].arguments["strict"] is False
    assert app.stats["manual_review"] == 1 and not app.stats["new_files"]
    assert not list(tmp_path.glob("*.pdf")), "it was filed in the archive"
    assert len(list((tmp_path / "review").glob("*.pdf"))) == 1
    said = " ".join(capsys.readouterr().out.split())
    assert "It names other days than it was listed under, so it was put in Manual Review" in said
    assert "could not be checked" not in said
    assert failures and failures[0][1] == "it names other days than it was listed under"


def _across_drives(monkeypatch, tmp_path, copy_fails=False, unlink_fails=False):
    """Put Manual Review on another drive and stand in for copy or unlink failures."""
    replace, unlink = shared_folder._rename_refusing, os.unlink
    read = shared_folder.open_to_read

    def moved(self, target, **kwargs):
        if self.parent == tmp_path and Path(target).parent == tmp_path / "review":
            raise OSError(errno.EXDEV, "different drives")
        return replace(self, target, **kwargs)

    def removed(self, *a, **kw):
        if unlink_fails and Path(self).parent == tmp_path and Path(self).suffix == ".pdf":
            raise OSError("held by another program")
        return unlink(self, *a, **kw)

    def copying(source, mode):
        f = read(source, mode)
        if copy_fails and source.parent == tmp_path and source.suffix == ".pdf":
            read_chunk = f.read

            def partial(size):
                if f.tell():
                    raise OSError("held by another program")
                return read_chunk(min(size, 5))
            f.read = partial
        return f
    monkeypatch.setattr(shared_folder, "_rename_refusing", moved)
    monkeypatch.setattr(os, "unlink", removed)
    monkeypatch.setattr(shared_folder, "open_to_read", copying)


def _record(app):
    (only,) = app.progress.written.values()
    return only


@pytest.mark.parametrize("published", [False, True])
def test_a_move_error_does_not_take_the_replacement_statement(tmp_path, monkeypatch, published):
    Refused().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    rename = shared_folder._rename_refusing
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"a later statement")

    def failed(source, target):
        if source.parent == tmp_path and source.suffix == ".pdf":
            if published:
                rename(source, target)
            replacement.replace(source)
            raise OSError(errno.EIO, "the drive lost its answer")
        return rename(source, target)

    monkeypatch.setattr(shared_folder, "_rename_refusing", failed)
    app.process(_docs()[:1])

    (left,) = tmp_path.glob("*.pdf")
    assert left.read_bytes() == b"a later statement"
    kept = list(app.paths.manual_review.iterdir())
    if published:
        (review,) = kept
        assert review.read_bytes().startswith(b"%PDF-")
        assert _record(app)["pdf_path"] == str(review)
    else:
        assert not kept and _record(app)["pdf_path"] == ""


def test_a_statement_moves_to_review_on_another_drive(
        tmp_path, monkeypatch, capsys):
    Refused().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    _across_drives(monkeypatch, tmp_path)
    app.process(_docs()[:1])
    assert not list(tmp_path.glob("*.pdf")), "left in the archive under its name"
    kept = list((tmp_path / "review").glob("*.pdf"))
    assert len(kept) == 1 and kept[0].read_bytes()[:5] == b"%PDF-"
    assert _record(app)["pdf_path"] == str(kept[0])
    said = " ".join(capsys.readouterr().out.split())
    assert "so it was put in Manual Review" in said


@pytest.mark.parametrize("when", ["before reading", "after copying", "before unlink"])
def test_a_replacement_statement_is_left_out_of_the_originals_record(tmp_path, monkeypatch, when):
    Refused().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    rename = shared_folder._rename_refusing
    write = shared_folder._write_review_copy
    unlink = os.unlink
    replacement = tmp_path / "replacement"
    replacement.write_bytes(b"a later statement")

    def across(source, target, **kwargs):
        if source.parent == tmp_path and source.suffix == ".pdf":
            raise OSError(errno.EXDEV, "different drives")
        return rename(source, target, **kwargs)

    def copy(source, *args, **kwargs):
        if when == "before reading" and replacement.exists():
            replacement.replace(source)
        copied = write(source, *args, **kwargs)
        if when == "after copying" and replacement.exists():
            replacement.replace(source)
        return copied

    def removed(source, *args, **kwargs):
        if when == "before unlink" and Path(source).parent == tmp_path:
            replacement.replace(source)
            raise PermissionError(errno.EACCES, "held")
        unlink(source, *args, **kwargs)

    monkeypatch.setattr(shared_folder, "_rename_refusing", across)
    monkeypatch.setattr(shared_folder, "_write_review_copy", copy)
    monkeypatch.setattr(os, "unlink", removed)
    app.process(_docs()[:1])
    (left,) = tmp_path.glob("*.pdf")
    assert left.read_bytes() == b"a later statement"
    record = _record(app)
    assert app.stats["manual_review"] == 1
    if when == "before reading":
        assert not list(app.paths.manual_review.iterdir())
        assert record["pdf_path"] == record["pdf_filename"] == ""
    else:
        (kept,) = app.paths.manual_review.iterdir()
        assert kept.read_bytes() == sample_pdf()
        assert record["pdf_path"] == str(kept) and record["pdf_filename"] == kept.name


def test_the_copy_across_drives_leaves_an_occupied_review_name_alone(tmp_path, monkeypatch):
    Refused().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    _across_drives(monkeypatch, tmp_path)
    choose = app_mod.unique_path
    arrived = []

    def racing(folder, *args, **kwargs):
        path = choose(folder, *args, **kwargs)
        if path.parent == tmp_path / "review" and not arrived:
            path.write_bytes(b"already here")
            arrived.append(path)
        return path

    monkeypatch.setattr(app_mod, "unique_path", racing)
    app.process(_docs()[:1])
    assert arrived[0].read_bytes() == b"already here"
    kept = Path(_record(app)["pdf_path"])
    assert kept != arrived[0] and kept.read_bytes().startswith(b"%PDF-")
    assert not list(tmp_path.glob("*.pdf"))


def test_a_statement_that_cannot_be_copied_stays_under_its_name(
        tmp_path, monkeypatch, capsys):
    Refused().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    _across_drives(monkeypatch, tmp_path, copy_fails=True)
    app.process(_docs()[:1])
    (left,) = tmp_path.glob("*.pdf")
    assert left.read_bytes().startswith(b"%PDF-")
    assert not list((tmp_path / "review").glob("*.pdf")), "a part of a copy was left"
    assert _record(app)["pdf_path"] == str(left) and app.stats["manual_review"] == 1
    said = " ".join(capsys.readouterr().out.split())
    assert "Move it out of that folder yourself" in said


def test_a_share_that_cannot_publish_the_copy_safely_keeps_the_original(
        tmp_path, monkeypatch, capsys):
    Refused().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)

    def unsupported(*args, **kwargs):
        raise OSError(errno.ENOTSUP, "cannot publish exclusively")

    monkeypatch.setattr(app_mod.receipt_pdf, "move_to_review", unsupported)
    app.process(_docs()[:1])
    (left,) = tmp_path.glob("*.pdf")
    assert left.read_bytes().startswith(b"%PDF-") and _record(app)["pdf_path"] == str(left)
    assert not list(app.paths.manual_review.iterdir())
    assert "Move it out of that folder yourself" in capsys.readouterr().out


@pytest.mark.parametrize("move", ["refused", "source changed", "copy kept"])
def test_failed_pdf_validation_reports_where_the_file_is(tmp_path, monkeypatch, capsys, move):
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    doc = app_mod.Document(title="Tax Form", category="Tax Document")
    invalid = b"%PDF-1.4\n"

    def downloaded(page, dl_dir, date, out_path, **kwargs):
        out_path.write_bytes(invalid)
        return True

    def failed(source, target, *args, **kwargs):
        if move == "refused":
            raise PermissionError("held open")
        if move == "copy kept":
            source.rename(target)
        source.write_bytes(b"another file")
        raise shared_folder.ReviewSourceChanged(target if move == "copy kept" else None)

    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    monkeypatch.setattr(site, "download_bill", downloaded)
    monkeypatch.setattr(app_mod.receipt_pdf, "move_to_review", failed)
    app.download_one(app.page(), doc, "file.pdf")

    left = tmp_path / "file.pdf"
    kept = app.paths.manual_review / left.name
    said = capsys.readouterr().out
    if move == "refused":
        assert left.read_bytes() == invalid and _record(app)["pdf_path"] == str(left)
        assert "It is still in the original folder" in said
    else:
        assert left.read_bytes() == b"another file"
        if move == "copy kept":
            assert kept.read_bytes() == invalid and _record(app)["pdf_path"] == str(kept)
            assert "Moved to Manual Review" in said
            return
        assert _record(app)["pdf_path"] == ""
        assert "The source changed before a file reached Manual Review" in said
    assert not kept.exists() and "moved to manual review" not in said.lower()


@pytest.mark.parametrize("copy", [False, True], ids=["copied", "not copied"])
def test_a_statement_that_cannot_be_removed_either_is_pointed_at_where_it_is(
        tmp_path, monkeypatch, capsys, copy):
    """Removing it failed too. Its record said it was not kept, with the
    statement still in the archive under the name it would have been filed
    by. The record points at it there now, and says so."""
    Refused().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    _across_drives(monkeypatch, tmp_path, copy_fails=copy, unlink_fails=True)
    app.process(_docs()[:1])
    (left,) = list(tmp_path.glob("*.pdf"))
    record = _record(app)
    assert record["pdf_path"] == str(left)
    assert "still there under the name it would have been filed by" in record["notes"]
    assert not list(app.paths.manual_review.iterdir())
    said = " ".join(capsys.readouterr().out.split())
    assert "still there under the name it would have been filed by" in said
    assert "not kept" not in said


def test_two_statements_ending_on_the_same_day_are_told_apart_by_their_first_days(
        tmp_path, monkeypatch):
    """Both would be filed by one name. The second used to get " (2)",
    which names whichever was saved second. It gets the first day it
    covers, the same name on every run."""
    Checked().install(monkeypatch)
    app, _failures, _pressed = _app(tmp_path, monkeypatch)
    docs = []
    for first in ("2031-07-01", "2031-06-01"):
        ref = site.Period(start=first, end="2031-08-31")
        docs.append(app_mod.Document(title=ref.title(), category="Statement",
                                     summary="Statement", date=ref.end, href=ref.href()))
    app.process(docs)
    names = sorted((p.name for p in tmp_path.glob("*.pdf")), key=len)
    assert len(names) == 2, names
    plain, marked = names
    assert marked == plain[:-len(".pdf")] + " 2031-06-01.pdf", names


def test_the_run_says_how_many_it_could_not_tell_apart_by_the_day_they_were_made(capsys):
    listing = site.Listing([], counts={site.READY: 1, site.UNREAD_SAME_DAY: 2},
                           unread=[{"reads_as": site.UNREAD_SAME_DAY}] * 2)
    app_mod.App._say_business_listing(object.__new__(app_mod.App), listing)
    said = " ".join(capsys.readouterr().out.split())
    assert "2 this app could not read" in said
    assert "That count includes 2 known only by the day PayPal made them" in said


def test_the_stand_in_refuses_what_the_real_call_would():
    """If this passed a keyword deliver() does not take, the tests above
    would fail the way 0.34.0 failed on a real account."""
    with pytest.raises(TypeError):
        StrictDelivery()._fake("deliver")(
            object(), delivery.DocumentRequest(), "x.pdf",
            is_safe_url=lambda u: True, not_a_real_keyword=1)


def test_a_file_that_took_the_name_meanwhile_is_left_alone(tmp_path, monkeypatch):
    """The core refuses to move a statement over a file that came while it was
    on its way. An empty one, or one that is no PDF, was then deleted here as
    if a failed capture had left it (#333)."""
    theirs = []

    def refused(page, request, out_path, **kw):
        Path(out_path).write_bytes(b"a file a sync client put here")
        theirs.append(Path(out_path))
        return delivery.Delivery(delivery.NOT_PLACED, delivery.DOWNLOAD)
    monkeypatch.setattr(delivery, "deliver", refused)
    app, _, _ = _app(tmp_path, monkeypatch)
    app.process(_docs()[:1])
    assert app.stats["failed"] == 1
    assert theirs[0].read_bytes() == b"a file a sync client put here"
