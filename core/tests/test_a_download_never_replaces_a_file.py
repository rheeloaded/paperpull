"""A download is never put over a file that came meanwhile, and the start of
a PDF never gets a document's name (#333).

An app asks for a name nothing has before it asks for the document. A sync
client or another run can put a file there while the document is on its way,
and the move at the end wrote over it. And an answer holding only
"%PDF-1.7" was filed under the document's name, where a program watching the
folder could take it, before the app's own check moved it to Manual Review.
"""
import errno
import io
import os
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import delivery as D
from paperpull_core import pdf_reader, receipt_pdf, shared_folder
from paperpull_core.storage import unique_path

SOMEBODY_ELSES = b"a file a sync client put here"


def pdf(pages=3, password=None) -> bytes:
    from pypdf import PdfWriter
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(612, 792)
    if password is not None:
        w.encrypt(password, owner_password="owner", algorithm="RC4-128")
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


WHOLE = pdf()


def by_place(data, out):
    return D.place(data, out)


def by_render(data, out):
    return D.render(None, lambda staged: staged.write_bytes(data), out)


def by_deliver(data, out):
    from paperpull_core import capture
    was = capture.fetch_pdf
    capture.fetch_pdf = lambda *a, **kw: data
    try:
        return D.deliver(None, D.DocumentRequest(url="https://bank.example/1.pdf"), out,
                         is_safe_url=lambda u: True)
    finally:
        capture.fetch_pdf = was


WAYS = [by_place, by_render, by_deliver]


def appears_during_the_check(monkeypatch, out, data=SOMEBODY_ELSES):
    """A file put at `out` while the staged document is checked, after the
    app chose the name and before the move."""
    real = D.distinguish

    def check(*a, **kw):
        out.write_bytes(data)
        return real(*a, **kw)
    monkeypatch.setattr(D, "distinguish", check)


def no_such_rename(monkeypatch, code=errno.EINVAL):
    def refuse(src, dst):
        raise OSError(code, os.strerror(code))
    monkeypatch.setattr(shared_folder, "_rename_refusing", refuse, raising=False)


# -- a name taken meanwhile ----------------------------------------------------

@pytest.mark.parametrize("way", WAYS)
def test_a_file_that_came_meanwhile_is_kept(way, tmp_path, monkeypatch):
    out = tmp_path / "s.pdf"
    appears_during_the_check(monkeypatch, out)
    got = way(WHOLE, out)
    assert got.outcome == D.NOT_PLACED and not got.ok
    assert out.read_bytes() == SOMEBODY_ELSES
    assert os.listdir(tmp_path) == ["s.pdf"], "nothing is left staged"


def test_a_file_that_came_meanwhile_is_kept_where_no_rename_refuses(tmp_path, monkeypatch):
    out = tmp_path / "s.pdf"
    no_such_rename(monkeypatch)
    appears_during_the_check(monkeypatch, out)
    assert D.place(WHOLE, out).outcome == D.NOT_PLACED
    assert out.read_bytes() == SOMEBODY_ELSES
    assert os.listdir(tmp_path) == ["s.pdf"]


def test_the_next_run_saves_it_under_a_free_name(tmp_path, monkeypatch):
    out = unique_path(tmp_path, "s.pdf", distinguisher="A17")
    with monkeypatch.context() as m:
        appears_during_the_check(m, out)
        assert not D.place(WHOLE, out).ok
    again = unique_path(tmp_path, "s.pdf", distinguisher="A17")
    assert D.place(WHOLE, again).ok
    assert again != out and again.read_bytes() == WHOLE
    assert out.read_bytes() == SOMEBODY_ELSES


def test_a_download_again_keeps_both_or_takes_the_name_of_one_deleted(tmp_path):
    """What --redownload does in every app that uses delivery. It asks
    unique_path for a name like any download, so it never replaces."""
    first = unique_path(tmp_path, "s.pdf")
    assert D.place(WHOLE, first).ok
    other = pdf(pages=5)
    second = unique_path(tmp_path, "s.pdf")
    assert D.place(other, second).ok
    assert (first.read_bytes(), second.read_bytes()) == (WHOLE, other)
    first.unlink()
    third = unique_path(tmp_path, "s.pdf")
    assert third == first and D.place(other, third).ok


APPS = Path(__file__).resolve().parents[2] / "apps"
USES_DELIVERY = sorted({p.parent.name for p in APPS.glob("*/*.py")
                        if re.search(r"delivery\.(place|deliver|render)\(",
                                     p.read_text(encoding="utf-8"))})


@pytest.mark.parametrize("app", USES_DELIVERY)
def test_every_app_gives_delivery_a_name_nothing_has(app):
    """Nothing tells delivery it may replace a file, so an app that named the
    file itself could never save a document a second time."""
    source = "".join(p.read_text(encoding="utf-8") for p in (APPS / app).glob("*.py")
                     if p.name.endswith(("_docs.py", "_receipts.py")))
    named = re.findall(r"\bout_path = (\w+)", source)
    assert "unique_path" in named and set(named) <= {"unique_path", "opened", "Path"}, named


def test_the_apps_that_use_delivery_were_found():
    assert len(USES_DELIVERY) >= 19


# -- the move ------------------------------------------------------------------

@pytest.fixture(params=["rename", "no such rename"])
def drive(request, monkeypatch):
    if request.param == "no such rename":
        no_such_rename(monkeypatch)
    return request.param


def test_a_file_is_moved_to_a_free_name(drive, tmp_path):
    src, dst = tmp_path / "a.pdf.delivering", tmp_path / "a.pdf"
    src.write_bytes(WHOLE)
    shared_folder.move_new(src, dst)
    assert dst.read_bytes() == WHOLE and os.listdir(tmp_path) == ["a.pdf"]
    assert os.stat(dst).st_nlink == 1


def test_a_taken_name_is_refused_and_both_files_stay(drive, tmp_path):
    src, dst = tmp_path / "a.pdf.delivering", tmp_path / "a.pdf"
    src.write_bytes(WHOLE)
    for there in (SOMEBODY_ELSES, b""):
        dst.write_bytes(there)
        with pytest.raises(FileExistsError):
            shared_folder.move_new(src, dst)
        assert (src.read_bytes(), dst.read_bytes()) == (WHOLE, there)


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a right on Windows")
def test_a_link_that_leads_nowhere_takes_the_name_too(drive, tmp_path):
    src, dst = tmp_path / "a.pdf.delivering", tmp_path / "a.pdf"
    src.write_bytes(WHOLE)
    dst.symlink_to(tmp_path / "gone.pdf")
    with pytest.raises(FileExistsError):
        shared_folder.move_new(src, dst)
    assert dst.is_symlink() and not (tmp_path / "gone.pdf").exists()


@pytest.mark.skipif(os.name == "nt", reason="Windows' own rename refuses a taken name")
@pytest.mark.parametrize("code", [errno.EINVAL, errno.ENOSYS, errno.EPERM, errno.EOPNOTSUPP])
def test_each_way_a_drive_says_it_has_no_such_rename(code, tmp_path, monkeypatch):
    no_such_rename(monkeypatch, code)
    src, dst = tmp_path / "a.pdf.delivering", tmp_path / "a.pdf"
    src.write_bytes(WHOLE)
    shared_folder.move_new(src, dst)
    assert dst.read_bytes() == WHOLE


@pytest.mark.skipif(os.name == "nt", reason="Windows' own rename refuses a taken name")
def test_what_is_written_into_the_name_while_it_is_held_is_kept(tmp_path, monkeypatch):
    no_such_rename(monkeypatch)
    src, dst = tmp_path / "a.pdf.delivering", tmp_path / "a.pdf"
    src.write_bytes(WHOLE)
    real = os.close

    def close(fd):
        real(fd)
        dst.write_bytes(SOMEBODY_ELSES)
    with monkeypatch.context() as m:
        m.setattr(shared_folder.os, "close", close)
        with pytest.raises(FileExistsError):
            shared_folder.move_new(src, dst)
    assert (src.read_bytes(), dst.read_bytes()) == (WHOLE, SOMEBODY_ELSES)


@pytest.mark.skipif(os.name == "nt", reason="Windows' own rename refuses a taken name")
def test_a_move_that_fails_leaves_no_empty_file_under_the_name(tmp_path, monkeypatch):
    no_such_rename(monkeypatch)
    src, dst = tmp_path / "a.pdf.delivering", tmp_path / "a.pdf"
    src.write_bytes(WHOLE)

    def held(*a, **kw):
        raise PermissionError(errno.EACCES, "in use by another process")
    monkeypatch.setattr(shared_folder.os, "replace", held)
    with pytest.raises(PermissionError):
        shared_folder.move_new(src, dst)
    assert os.listdir(tmp_path) == ["a.pdf.delivering"]


def test_windows_renames_once_and_never_replaces(tmp_path, monkeypatch):
    """Windows' rename refuses a taken name by itself, error 183, which Python
    raises as FileExistsError. Stood in for here, so this runs anywhere."""
    asked = []

    def rename(src, dst):
        asked.append((src, dst))
        raise FileExistsError(errno.EEXIST, "Cannot create a file when that file already exists")

    def never(*a, **kw):
        raise AssertionError("a move that can replace a file")
    with monkeypatch.context() as m:
        m.setattr(shared_folder.os, "name", "nt")
        m.setattr(shared_folder.os, "rename", rename)
        m.setattr(shared_folder.os, "replace", never)
        with pytest.raises(FileExistsError):
            shared_folder.move_new("a.pdf.delivering", "a.pdf")
    assert asked == [("a.pdf.delivering", "a.pdf")]


# -- a PDF cut short -----------------------------------------------------------

CUT = {"the signature alone": b"%PDF-1.7",
       "half of it": WHOLE[:len(WHOLE) // 2],
       "all but its end": WHOLE[:int(len(WHOLE) * 0.97)],
       "most of a long one": pdf(pages=300)[:-600],
       "with zeros after it": WHOLE[:len(WHOLE) // 2] + b"\0" * 5000}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("which", sorted(CUT))
def test_the_start_of_a_pdf_never_gets_the_name(which, way, tmp_path, monkeypatch):
    moved = []
    monkeypatch.setattr(shared_folder, "move_new", lambda *a: moved.append(a), raising=False)
    got = way(CUT[which], tmp_path / "s.pdf")
    assert got.outcome == D.CUT_SHORT and not got.ok
    assert not moved and os.listdir(tmp_path) == []
    assert "cut short" in got.say()
    assert D.summarize(got.report())


ODD = {"a web page after its end": WHOLE + b"<html>" + b"j" * 50000,
       "zeros after its end": WHOLE + b"\0" * 50000,
       "encrypted with no password to open it": pdf(password=""),
       "the same, with more after its end": pdf(password="") + b"j" * 50000}


@pytest.mark.parametrize("which", sorted(ODD))
def test_an_odd_pdf_the_later_check_accepts_is_saved(which, tmp_path):
    out = tmp_path / "s.pdf"
    assert D.place(ODD[which], out).outcome == D.SAVED
    assert receipt_pdf.validate_pdf(out, 100).ok
    assert out.read_bytes() == ODD[which]


@pytest.mark.parametrize("data", [pdf(password="secret"), pdf(password="secret") + b"j" * 50000,
                                  b"%PDF-1.7\n" + b"x" * 3000 + b"\n%%EOF\n"],
                         ids=["password", "password and more after its end", "unreadable"])
def test_a_whole_pdf_nobody_here_can_open_still_goes_to_the_app(data, tmp_path):
    """The app moves it to Manual Review, and a person may be able to open
    it. Destroyed here, it would be asked for and destroyed on every run."""
    out = tmp_path / "s.pdf"
    assert D.place(data, out).ok
    assert not receipt_pdf.validate_pdf(out, 100).ok


@pytest.mark.parametrize("read", [pdf_reader.Read(over_limit="too slow", kind=pdf_reader.OVER_LIMIT),
                                  pdf_reader.Read(kind="PermissionError", error="in use"),
                                  pdf_reader.Read(kind="ModuleNotFoundError", error="no pypdf")],
                         ids=lambda r: r.kind)
def test_a_reader_that_could_not_look_refuses_nothing(read, tmp_path, monkeypatch):
    monkeypatch.setattr(pdf_reader, "read", lambda *a, **kw: read)
    assert D.place(WHOLE + b"j" * 50000, tmp_path / "s.pdf").ok


def test_a_pdf_with_its_end_is_not_read_a_second_time(tmp_path, monkeypatch):
    def never(*a, **kw):
        raise AssertionError("read again")
    monkeypatch.setattr(pdf_reader, "read", never)
    assert D.place(WHOLE, tmp_path / "s.pdf").ok


# -- a run stopped in the middle -----------------------------------------------

def test_a_run_stopped_while_it_prints_leaves_nothing(tmp_path):
    def draw(staged):
        staged.write_bytes(WHOLE[:200])
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        D.render(None, draw, tmp_path / "s.pdf")
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize("way", WAYS)
def test_a_run_stopped_while_it_checks_leaves_nothing(way, tmp_path, monkeypatch):
    def stopped(*a, **kw):
        raise KeyboardInterrupt
    monkeypatch.setattr(D, "distinguish", stopped)
    with pytest.raises(KeyboardInterrupt):
        way(WHOLE, tmp_path / "s.pdf")
    assert os.listdir(tmp_path) == []


def test_what_a_killed_run_left_is_no_pdf_and_is_cleared(tmp_path):
    left = []

    def draw(staged):
        left.append(staged.name)
        staged.write_bytes(WHOLE)
    out = tmp_path / "s.pdf"
    D.render(None, draw, out)
    out.unlink()
    (tmp_path / left[0]).write_bytes(WHOLE[:200])
    assert not left[0].lower().endswith(".pdf")
    assert unique_path(tmp_path, "s.pdf") == out
    assert D.place(WHOLE, out).ok and os.listdir(tmp_path) == ["s.pdf"]
