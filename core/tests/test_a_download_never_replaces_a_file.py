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
import threading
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
    if os.name == "nt":
        pytest.skip("Windows' own rename always refuses a taken name")

    def refuse(src, dst):
        raise OSError(code, os.strerror(code))
    monkeypatch.setattr(shared_folder, "_rename_refusing", refuse, raising=False)


def no_links(monkeypatch):
    def refuse(src, dst):
        raise PermissionError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(shared_folder.os, "link", refuse)


# -- a name taken meanwhile ----------------------------------------------------

@pytest.mark.parametrize("way", WAYS)
def test_a_file_that_came_meanwhile_is_kept(way, tmp_path, monkeypatch):
    out = tmp_path / "s.pdf"
    appears_during_the_check(monkeypatch, out)
    got = way(WHOLE, out)
    assert got.outcome == D.NOT_PLACED and not got.ok
    assert out.read_bytes() == SOMEBODY_ELSES
    assert os.listdir(tmp_path) == ["s.pdf"], "nothing is left staged"


@pytest.mark.parametrize("links", [True, False])
def test_a_file_that_came_meanwhile_is_kept_where_no_rename_refuses(links, tmp_path, monkeypatch):
    out = tmp_path / "s.pdf"
    no_such_rename(monkeypatch)
    if not links:
        no_links(monkeypatch)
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

@pytest.fixture(params=["rename", "link", "neither"])
def drive(request, monkeypatch):
    """A drive of each kind move_new knows. The second has no rename that
    refuses a taken name, and the third makes no hard links either."""
    if request.param != "rename":
        no_such_rename(monkeypatch)
    if request.param == "neither":
        no_links(monkeypatch)
    return request.param


@pytest.fixture
def neither(monkeypatch):
    no_such_rename(monkeypatch)
    no_links(monkeypatch)


@pytest.fixture
def files(tmp_path):
    src, dst = tmp_path / ".0.delivering", tmp_path / "a.pdf"
    src.write_bytes(WHOLE)
    return src, dst


def test_a_file_is_moved_to_a_free_name(drive, files, tmp_path):
    src, dst = files
    shared_folder.move_new(src, dst)
    assert dst.read_bytes() == WHOLE and os.listdir(tmp_path) == ["a.pdf"]
    assert os.stat(dst).st_nlink == 1


def test_a_drive_that_does_not_say_whether_the_name_is_taken_moves_nothing(
        neither, files, monkeypatch):
    src, dst = files
    dst.write_bytes(SOMEBODY_ELSES)
    real = os.lstat

    def lstat(path, *a, **kw):
        if os.fspath(path) == str(dst):
            raise OSError(errno.EIO, "no answer")
        return real(path, *a, **kw)
    with monkeypatch.context() as m:
        m.setattr(os, "lstat", lstat)
        with pytest.raises(OSError):
            shared_folder.move_new(src, dst)
    assert (src.read_bytes(), dst.read_bytes()) == (WHOLE, SOMEBODY_ELSES)


@pytest.mark.parametrize("code", [errno.EIO, errno.ETIMEDOUT, errno.ESTALE])
def test_a_link_whose_answer_was_lost_never_leads_to_a_move_that_replaces(code, files, monkeypatch):
    no_such_rename(monkeypatch)

    def link(*a, **kw):
        raise OSError(code, "no answer")
    monkeypatch.setattr(os, "link", link)
    monkeypatch.setattr(os, "replace", lambda *a: pytest.fail("moved with a replacing rename"))
    src, dst = files
    with pytest.raises(OSError):
        shared_folder.move_new(src, dst)
    assert src.read_bytes() == WHOLE and not dst.exists()


def test_a_taken_name_is_refused_and_both_files_stay(drive, files):
    src, dst = files
    for there in (SOMEBODY_ELSES, b""):
        dst.write_bytes(there)
        with pytest.raises(FileExistsError):
            shared_folder.move_new(src, dst)
        assert (src.read_bytes(), dst.read_bytes()) == (WHOLE, there)


@pytest.mark.skipif(os.name == "nt", reason="making a link needs a right on Windows")
def test_a_link_that_leads_nowhere_takes_the_name_too(drive, files, tmp_path):
    src, dst = files
    dst.symlink_to(tmp_path / "gone.pdf")
    with pytest.raises(FileExistsError):
        shared_folder.move_new(src, dst)
    assert dst.is_symlink() and not (tmp_path / "gone.pdf").exists()


@pytest.mark.parametrize("code", [errno.EINVAL, errno.ENOSYS, errno.EPERM, errno.EOPNOTSUPP])
def test_each_way_a_drive_says_it_has_no_such_rename(code, files, monkeypatch):
    no_such_rename(monkeypatch, code)
    src, dst = files
    shared_folder.move_new(src, dst)
    assert dst.read_bytes() == WHOLE


def test_a_drive_with_links_never_shows_an_empty_file_or_replaces_one(files, monkeypatch):
    no_such_rename(monkeypatch)

    def never(*a, **kw):
        raise AssertionError("a move that can replace a file")
    monkeypatch.setattr(shared_folder.os, "replace", never)
    src, dst = files
    shared_folder.move_new(src, dst)
    assert dst.read_bytes() == WHOLE and not src.exists()


@pytest.mark.parametrize("code", [errno.EEXIST, errno.ETIMEDOUT, errno.EIO])
def test_a_link_made_whose_answer_was_lost_is_the_file_itself(code, files, tmp_path, monkeypatch):
    """A network drive can make the link and lose the answer, and gives an
    error, or asks again and is told its own link is there."""
    no_such_rename(monkeypatch)
    real = os.link

    def link(src, dst):
        real(src, dst)
        raise OSError(code, os.strerror(code))
    monkeypatch.setattr(shared_folder.os, "link", link)
    src, dst = files
    shared_folder.move_new(src, dst)
    assert dst.read_bytes() == WHOLE and os.listdir(tmp_path) == ["a.pdf"]


def test_a_file_that_comes_while_a_link_is_tried_is_kept(files, monkeypatch):
    no_such_rename(monkeypatch)
    src, dst = files

    def link(*a):
        dst.write_bytes(SOMEBODY_ELSES)
        raise PermissionError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(shared_folder.os, "link", link)
    with pytest.raises(FileExistsError):
        shared_folder.move_new(src, dst)
    assert (src.read_bytes(), dst.read_bytes()) == (WHOLE, SOMEBODY_ELSES)


def test_a_drive_with_neither_way_never_shows_an_empty_file(neither, files, monkeypatch):
    """An empty file held the name for a moment, and every way of giving it
    back could lose a file somebody else put there."""
    def never(*a, **kw):
        raise AssertionError("a file made under the name")
    monkeypatch.setattr(shared_folder.os, "open", never)
    src, dst = files
    shared_folder.move_new(src, dst)
    assert dst.read_bytes() == WHOLE and not src.exists()


def test_a_move_that_fails_leaves_nothing_under_the_name(neither, files, tmp_path, monkeypatch):
    def held(*a, **kw):
        raise PermissionError(errno.EACCES, "in use by another process")
    monkeypatch.setattr(shared_folder.os, "replace", held)
    with pytest.raises(PermissionError):
        shared_folder.move_new(*files)
    assert os.listdir(tmp_path) == [files[0].name]


def test_a_name_holding_a_nul_is_refused(files, tmp_path):
    """The C library reads a name up to its NUL, so the file went to another."""
    src, dst = files
    for a, b in ((src, str(dst) + "\0.pdf"), (str(src) + "\0x", dst)):
        with pytest.raises(ValueError):
            shared_folder.move_new(a, b)
    assert os.listdir(tmp_path) == [src.name]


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


NO_TABLE = WHOLE.replace(b"startxref", b"startxxxx")
UNOPENED = {"a password": pdf(password="secret"),
            "a password and more after its end": pdf(password="secret") + b"j" * 50000,
            "unreadable": b"%PDF-1.7\n" + b"x" * 3000 + b"\n%%EOF\n",
            "a damaged table and zeros after its end": NO_TABLE + b"\0" * 3000,
            "an end across two pieces read": b"%PDF-1.7\n".ljust((1 << 20) - 2, b"x") + b"%%EOF" + b"\0" * 3000,
            "cut short after an earlier end": NO_TABLE + WHOLE[9:] [:400] + b"x" * 3000}


@pytest.mark.parametrize("data", UNOPENED.values(), ids=UNOPENED.keys())
def test_a_whole_pdf_nobody_here_can_open_still_goes_to_the_app(data, tmp_path):
    """The app moves it to Manual Review, and a person may be able to open
    it. Destroyed here, it would be asked for and destroyed on every run."""
    out = tmp_path / "s.pdf"
    assert D.place(data, out).ok
    assert not receipt_pdf.validate_pdf(out, 100).ok


@pytest.mark.parametrize("read", [pdf_reader.Read(over_limit="too slow", kind=pdf_reader.OVER_LIMIT),
                                  pdf_reader.Read(kind="PermissionError", error="in use"),
                                  pdf_reader.Read(kind="TimeoutError", error="timed out"),
                                  pdf_reader.Read(kind="ConnectionResetError", error="gone"),
                                  pdf_reader.Read(kind="RecursionError", error="too deep"),
                                  pdf_reader.Read(kind="ModuleNotFoundError", error="no pypdf")],
                         ids=lambda r: r.kind)
def test_a_reader_that_could_not_look_refuses_nothing(read, tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(pdf_reader, "read", lambda *a, **kw: asked.append(a) or read)
    assert D.place(WHOLE.replace(b"%%EOF", b"") + b"j" * 50000, tmp_path / "s.pdf").ok
    assert asked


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


def staged_name(tmp_path) -> str:
    seen = []

    def draw(staged):
        seen.append(staged)
        staged.write_bytes(WHOLE)
    assert D.render(None, draw, tmp_path / "named.pdf").ok
    (tmp_path / "named.pdf").unlink()
    assert seen[0].parent == tmp_path
    return seen[0].name


def test_a_staged_file_has_a_name_of_its_own_that_is_no_pdfs(tmp_path):
    first, second = staged_name(tmp_path), staged_name(tmp_path)
    assert first != second
    assert not first.lower().endswith(".pdf") and "named" not in first


def test_a_run_never_files_what_another_run_staged_meanwhile(tmp_path, monkeypatch):
    """Two runs can choose one free name, on two machines say. The staged
    file was named for it too, so the first filed the second's document on
    the strength of its own check."""
    out, other, real = tmp_path / "s.pdf", pdf(pages=7), D.distinguish
    staged_too, first_is_done, second = threading.Event(), threading.Event(), []

    def check(staged, *a, **kw):
        verdict = real(staged, *a, **kw)
        if threading.current_thread() in second:
            staged_too.set()
            assert first_is_done.wait(30)
        else:
            # Checked, and before it is moved the second run stages its own.
            second.append(threading.Thread(target=lambda: ended.append(D.place(other, out))))
            second[0].start()
            assert staged_too.wait(30)
        return verdict
    ended = []
    monkeypatch.setattr(D, "distinguish", check)
    first = D.place(WHOLE, out)
    first_is_done.set()
    second[0].join(30)
    assert first.ok and out.read_bytes() == WHOLE
    assert [got.outcome for got in ended] == [D.NOT_PLACED]
    assert os.listdir(tmp_path) == ["s.pdf"]


def test_a_run_never_clears_what_another_run_has_staged(tmp_path):
    out = tmp_path / "s.pdf"
    other = tmp_path / staged_name(tmp_path)
    other.write_bytes(WHOLE[:100])
    D._looked_through.clear()
    assert D.place(WHOLE, out).ok
    assert other.read_bytes() == WHOLE[:100]


def test_a_download_staged_now_stays_however_old_its_file_is(tmp_path):
    """A download moved here from the browser's folder brings its time along,
    and another run took it away while it was being checked."""
    other = tmp_path / staged_name(tmp_path)
    other.write_bytes(WHOLE)
    os.utime(other, (1, 1))
    D._looked_through.clear()
    assert D.place(WHOLE, tmp_path / "s.pdf").ok
    assert other.read_bytes() == WHOLE


def test_what_a_killed_run_left_goes_a_day_later_and_nothing_else_does(tmp_path, monkeypatch):
    """A document's own name with the ending is Robinhood's, which a record
    can name, so it stays however old it is."""
    with monkeypatch.context() as m:
        m.setattr(D.time, "time", lambda: 1_900_000_000)
        old = tmp_path / staged_name(tmp_path)
    monkeypatch.setattr(D.time, "time", lambda: 1_900_000_000 + D.LEFT_AFTER_SECONDS + 60)
    stays = [tmp_path / "2031-01-01 Testco Form.pdf.delivering", tmp_path / ".1-2.pdf.delivering",
             tmp_path / "old.pdf"]
    for p in [old] + stays:
        p.write_bytes(WHOLE[:100])
    D._looked_through.clear()
    assert D.place(WHOLE, tmp_path / "s.pdf").ok
    assert not old.exists() and all(p.exists() for p in stays)


def test_a_refile_on_a_link_only_drive_that_fails_is_an_error_its_app_handles(files, monkeypatch):
    """Rename's refile moves unstaged but is no review move. On a drive with
    links and no refusing rename, a drive that stops answering once the
    link is made gives an OSError the app catches, never the Manual Review
    stop (review)."""
    no_such_rename(monkeypatch)
    src, dst = files
    real_link, real_lstat, linked = shared_folder.os.link, shared_folder.os.lstat, []

    def link(*a, **kw):
        real_link(*a, **kw)
        linked.append(True)

    def lstat(path, *a, **kw):
        if linked:
            raise OSError(errno.ESTALE, "Stale file handle")
        return real_lstat(path, *a, **kw)

    monkeypatch.setattr(shared_folder.os, "link", link)
    monkeypatch.setattr(shared_folder.os, "lstat", lstat)
    try:
        with pytest.raises(OSError):
            shared_folder.move_new(src, dst, staged=False)
    except SystemExit:
        pytest.fail("a refile was stopped as a review move")


def test_a_review_move_on_a_drive_with_neither_way_stops(neither, files):
    src, dst = files
    with pytest.raises(shared_folder.ReviewMoveStopped):
        shared_folder.move_new(src, dst, staged=False, review=True)
    assert src.read_bytes() == WHOLE and not dst.exists()
