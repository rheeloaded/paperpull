"""No save the core does is put over a file that came meanwhile, and nothing
an app does after a refused one touches that file (#362).

An app asks for a free name first and for the document after. What capture,
save_download and the print helpers then wrote went over whatever had come
under that name since, from a sync client or another run. An app's cleanup
after a failed save is the other half, since it deletes what is at the name.
"""
import base64
import errno
import os
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import capture, delivery, receipt_pdf, shared_folder
from paperpull_core.testkit import sample_pdf

SOMEBODY_ELSES = b"a file a sync client put here"
PDF = sample_pdf()
ADDRESS = "https://bank.example/1.pdf"


class Download:
    suggested_filename = "statement.pdf"

    def __init__(self, folder, data=PDF):
        self._own = folder / "browsers-own"
        self._own.write_bytes(data)

    def path(self):
        return str(self._own)

    def failure(self):
        return None

    def cancel(self):
        pass


class Session:
    def __init__(self, data):
        self.data = data

    def send(self, what, args=None):
        return {"data": base64.b64encode(self.data).decode()}

    def detach(self):
        pass


class Page:
    """A tab that prints, answers and holds a PDF."""

    def __init__(self, data=PDF, url=ADDRESS):
        self.data, self.url = data, url
        self.context = self
        self.request = self
        self.ok = True

    def new_cdp_session(self, page):
        return Session(self.data)

    def evaluate(self, script, arg=None):
        return "application/pdf"

    def pdf(self, **kw):
        return self.data

    def emulate_media(self, **kw):
        pass

    def wait_for_load_state(self, *a, **kw):
        pass

    def wait_for_timeout(self, ms):
        pass

    def go_back(self, **kw):
        pass


def safe(url):
    return True


# Each way the core saves a document, as f(out, folder, monkeypatch).

def by_save_download(out, folder, mp):
    receipt_pdf.save_download(Download(folder), out)
    return True


def by_event(out, folder, mp):
    return bool(capture.take_download(Download(folder), None, set(), out))


def _in_the_folder(folder):
    dl = folder / "downloads"
    dl.mkdir()
    before = capture.snapshot(dl)
    (dl / "statement.pdf").write_bytes(PDF)
    return dl, before


def by_folder(out, folder, mp):
    dl, before = _in_the_folder(folder)
    return capture.take_new_pdf(dl, before, out)


def by_event_of_the_folder(out, folder, mp):
    dl, before = _in_the_folder(folder)
    return bool(capture.take_download(Download(folder, b""), dl, before, out))


def by_new_tab(out, folder, mp):
    mp.setattr(capture, "fetch_as_b64", lambda *a, **kw: base64.b64encode(PDF).decode())
    return capture.take_new_tab(Page(), [Page()], out, safe)


def by_same_tab(out, folder, mp):
    mp.setattr(capture.intake, "body", lambda resp: PDF)
    page = Page()
    page.get = lambda *a, **kw: page
    return capture.take_same_tab(page, "https://bank.example/list", out, None, safe)


def by_asking_again(out, folder, mp):
    mp.setattr(capture.intake, "evaluate", lambda *a, **kw: base64.b64encode(PDF).decode())
    return capture.ask_again(Page(), [("GET", ADDRESS)], out, safe)


def by_print(out, folder, mp):
    receipt_pdf.print_page_to_pdf(Page(), out)
    return True


def by_headless_print(out, folder, mp):
    receipt_pdf._print_checked(Page(), out, lambda: None)
    return True


WAYS = [by_save_download, by_event, by_folder, by_event_of_the_folder, by_new_tab,
        by_same_tab, by_asking_again, by_print, by_headless_print]


def appears_before_the_move(mp, out, data=SOMEBODY_ELSES):
    """A file put at `out` once the document is staged, after every look at
    the name an app or the core could have taken, and before the move."""
    real = shared_folder.move_new

    def move(src, dst, **kw):
        if Path(dst) == out and not out.exists():
            out.write_bytes(data)
        return real(src, dst, **kw)
    mp.setattr(shared_folder, "move_new", move)


def saved(way, out, folder, mp):
    """Whether it was saved, a refusal raised or answered alike."""
    try:
        return way(out, folder, mp)
    except OSError as e:
        assert isinstance(e, FileExistsError)
        assert str(out.name) not in str(e), "an error can reach a record, without the name"
        return False


def left_in(folder):
    return sorted(p.name for p in folder.iterdir())


@pytest.fixture
def places(tmp_path):
    docs, other = tmp_path / "docs", tmp_path / "other"
    docs.mkdir()
    other.mkdir()
    return docs / "2026-01-02 Statement.pdf", other


@pytest.mark.parametrize("way", WAYS)
def test_a_document_is_saved_under_a_free_name(way, places, monkeypatch):
    out, other = places
    assert saved(way, out, other, monkeypatch)
    assert out.read_bytes() == PDF
    assert left_in(out.parent) == [out.name], "nothing is left staged"
    assert not shared_folder.name_taken(out)


@pytest.mark.parametrize("way", WAYS)
def test_a_file_that_comes_between_the_look_and_the_write_is_kept(way, places, monkeypatch):
    out, other = places
    appears_before_the_move(monkeypatch, out)
    assert not saved(way, out, other, monkeypatch)
    assert out.read_bytes() == SOMEBODY_ELSES
    assert left_in(out.parent) == [out.name]
    assert shared_folder.name_taken(out)


@pytest.mark.parametrize("way", WAYS)
def test_what_an_app_does_after_a_refused_save_leaves_the_file(way, places, monkeypatch):
    """The cleanup after a failed save, another way tried, and a move."""
    out, other = places
    appears_before_the_move(monkeypatch, out)
    assert not saved(way, out, other, monkeypatch)
    receipt_pdf.remove_unkept(out)
    shared_folder.remove_unkept(str(out), missing_ok=True)
    with pytest.raises(FileExistsError):
        shared_folder.write_bytes(out, PDF)
    src = other / "held.pdf"
    src.write_bytes(PDF)
    with pytest.raises(FileExistsError):
        shared_folder.move(src, out)
    assert out.read_bytes() == SOMEBODY_ELSES and src.read_bytes() == PDF


@pytest.mark.parametrize("way", [by_folder, by_event_of_the_folder])
def test_a_refused_folder_download_stays_where_the_browser_put_it(way, places, monkeypatch):
    out, other = places
    appears_before_the_move(monkeypatch, out)
    assert not saved(way, out, other, monkeypatch)
    assert (other / "downloads" / "statement.pdf").read_bytes() == PDF


def test_a_folder_download_on_another_drive_is_copied_and_never_replaces(places, monkeypatch):
    out, other = places
    src = other / "statement.pdf"
    src.write_bytes(PDF)
    real = shared_folder.move_new

    def across(a, b, **kw):
        if Path(a) == src:
            raise OSError(errno.EXDEV, "another drive")
        return real(a, b, **kw)
    monkeypatch.setattr(shared_folder, "move_new", across)
    out.write_bytes(SOMEBODY_ELSES)
    with pytest.raises(FileExistsError):
        shared_folder.move_in(src, out)
    assert out.read_bytes() == SOMEBODY_ELSES and src.read_bytes() == PDF
    out.unlink()
    shared_folder.move_in(src, out)
    assert out.read_bytes() == PDF and not src.exists()
    assert left_in(out.parent) == [out.name]


def test_a_delivery_refused_a_name_keeps_the_apps_cleanup_off_it(places, monkeypatch):
    out, _ = places
    appears_before_the_move(monkeypatch, out)
    assert delivery.place(PDF, out).outcome == delivery.NOT_PLACED
    shared_folder.remove_unkept(out)
    assert out.read_bytes() == SOMEBODY_ELSES


def test_a_save_that_fails_for_another_reason_guards_a_file_there_too(places, monkeypatch):
    """The core leaves nothing of its own at a name it did not save under."""
    out, other = places
    out.write_bytes(SOMEBODY_ELSES)
    real = os.open

    def full(path, flags, *a, **kw):
        if str(path).endswith(".part"):
            raise OSError(errno.ENOSPC, "no space left")
        return real(path, flags, *a, **kw)
    monkeypatch.setattr(shared_folder.os, "open", full)
    with pytest.raises(OSError, match="no space"):
        shared_folder.write_new(out, PDF)
    shared_folder.remove_unkept(out)
    assert out.read_bytes() == SOMEBODY_ELSES


def test_an_app_still_removes_what_it_saved_itself(places):
    out, _ = places
    shared_folder.write_new(out, b"not a document")
    shared_folder.remove_unkept(out)
    assert not out.exists()
    with pytest.raises(FileNotFoundError):
        shared_folder.remove_unkept(out)
    shared_folder.remove_unkept(out, missing_ok=True)


def test_a_name_given_up_again_can_be_used(places):
    out, _ = places
    out.write_bytes(SOMEBODY_ELSES)
    with pytest.raises(FileExistsError):
        shared_folder.write_new(out, PDF)
    out.unlink()
    assert not shared_folder.name_taken(out)
    shared_folder.write_bytes(out, PDF)
    shared_folder.remove_unkept(out)
    assert not out.exists()


# -- a receipt printed once more -----------------------------------------------

AGAIN = sample_pdf() + b"\n% printed again"


def test_a_second_print_takes_the_place_of_the_first(places):
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)
    receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    assert out.read_bytes() == AGAIN
    assert left_in(out.parent) == [out.name]


def test_a_print_takes_the_place_of_what_an_app_wrote_itself(places):
    out, _ = places
    shared_folder.write_bytes(out, PDF)
    receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    assert out.read_bytes() == AGAIN


def test_a_second_print_never_replaces_a_first_somebody_changed(places):
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)
    out.unlink()
    out.write_bytes(SOMEBODY_ELSES)
    with pytest.raises(FileExistsError):
        receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    receipt_pdf.remove_unkept(out)
    review = out.parent / "Manual Review"
    with pytest.raises(shared_folder.ReviewSourceChanged):
        receipt_pdf.move_to_review(out, review / out.name, 240)
    assert out.read_bytes() == SOMEBODY_ELSES
    assert left_in(out.parent) == [out.name]


def test_a_file_swapped_in_as_the_first_print_is_moved_aside_is_put_back(places, monkeypatch):
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)
    real = shared_folder.move_new
    calls = []

    def move(src, dst, **kw):
        if not calls:
            Path(src).unlink()
            Path(src).write_bytes(SOMEBODY_ELSES)
        calls.append(dst)
        return real(src, dst, **kw)
    monkeypatch.setattr(shared_folder, "move_new", move)
    with pytest.raises(FileExistsError):
        receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    assert out.read_bytes() == SOMEBODY_ELSES
    assert left_in(out.parent) == [out.name]
    assert shared_folder.name_taken(out)


def test_a_file_that_comes_while_the_first_print_is_aside_is_kept_and_so_is_the_print(
        places, monkeypatch):
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)
    appears_before_the_move(monkeypatch, out)
    with pytest.raises(FileExistsError):
        receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    assert out.read_bytes() == SOMEBODY_ELSES
    others = [p for p in out.parent.iterdir() if p != out]
    assert [p.read_bytes() for p in others] == [PDF], "nothing is lost"


def test_a_second_print_that_cannot_be_placed_puts_the_first_back(places, monkeypatch):
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)

    def refuse(staged, path):
        raise PermissionError(errno.EACCES, "held")
    monkeypatch.setattr(shared_folder, "place_new", refuse)
    with pytest.raises(PermissionError):
        receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    assert out.read_bytes() == PDF
    assert left_in(out.parent) == [out.name]
    assert not shared_folder.name_taken(out), "the first print is this run's own"


# -- a drive whose file numbers say nothing --------------------------------------

def _numbered(mp, number):
    """Every look at a name answered with number(path, its own number)."""
    def answering(real):
        def look(path, *a, **kw):
            st = real(path, *a, **kw)
            seen = {k: getattr(st, k) for k in dir(st) if k.startswith("st_")}
            seen["st_ino"] = number(path, st.st_ino)
            return SimpleNamespace(**seen)
        return look
    for name in ("lstat", "stat", "fstat"):
        mp.setattr(os, name, answering(getattr(os, name)))


def no_numbers(mp):
    """Some shares and virtual drives."""
    _numbered(mp, lambda path, ino: 0)


def a_new_number_when_renamed(mp):
    """FAT and exFAT, where a file's number can come from its folder entry."""
    _numbered(mp, lambda path, ino: ino if isinstance(path, int)
              else zlib.crc32(os.fsencode(os.path.basename(path))) + 1)


DRIVES = [no_numbers, a_new_number_when_renamed]


@pytest.mark.parametrize("drive", DRIVES)
def test_a_second_print_takes_the_place_of_the_first_on_such_a_drive(drive, places, monkeypatch):
    drive(monkeypatch)
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)
    receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    assert out.read_bytes() == AGAIN
    assert left_in(out.parent) == [out.name]
    assert not shared_folder.name_taken(out)
    # It failed its check too, so the app puts it aside.
    review = out.parent / "Manual Review"
    review.mkdir()
    kept = receipt_pdf.move_to_review(out, review / out.name, 240)
    assert kept.read_bytes() == AGAIN and not out.exists()


@pytest.mark.parametrize("drive", DRIVES)
def test_a_file_that_took_the_first_prints_name_is_kept_on_such_a_drive(
        drive, places, monkeypatch):
    """One of the same size, time and number."""
    drive(monkeypatch)
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)
    theirs = bytes(reversed(PDF))
    when = os.lstat(out).st_mtime_ns
    out.unlink()
    out.write_bytes(theirs)
    os.utime(out, ns=(when, when))
    with pytest.raises(FileExistsError):
        receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    receipt_pdf.remove_unkept(out)
    assert out.read_bytes() == theirs
    assert left_in(out.parent) == [out.name]


@pytest.mark.parametrize("drive", DRIVES)
def test_a_file_swapped_in_before_the_move_aside_is_put_back_on_such_a_drive(
        drive, places, monkeypatch):
    drive(monkeypatch)
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)
    theirs = bytes(reversed(PDF))
    real = shared_folder.move_new
    calls = []

    def move(src, dst, **kw):
        if not calls:
            when = os.lstat(src).st_mtime_ns
            Path(src).unlink()
            Path(src).write_bytes(theirs)
            os.utime(src, ns=(when, when))
        calls.append(dst)
        return real(src, dst, **kw)
    monkeypatch.setattr(shared_folder, "move_new", move)
    with pytest.raises(FileExistsError):
        receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    assert out.read_bytes() == theirs
    assert left_in(out.parent) == [out.name]


@pytest.mark.parametrize("drive", DRIVES)
def test_a_first_print_put_back_on_such_a_drive_is_the_runs_own_still(
        drive, places, monkeypatch):
    drive(monkeypatch)
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)

    def refuse(staged, path):
        raise PermissionError(errno.EACCES, "held")
    monkeypatch.setattr(shared_folder, "place_new", refuse)
    with pytest.raises(PermissionError):
        receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    assert out.read_bytes() == PDF
    assert not shared_folder.name_taken(out)


@pytest.mark.parametrize("numbers", [True, False])
def test_a_first_print_that_cannot_be_read_back_is_known_by_its_number_alone(
        numbers, places, monkeypatch):
    if not numbers:
        no_numbers(monkeypatch)
    out, _ = places
    receipt_pdf.print_page_to_pdf(Page(), out)

    def unreadable(path, *a):
        raise PermissionError(errno.EACCES, "held")
    monkeypatch.setattr(shared_folder, "read_plain", unreadable)
    if numbers:
        receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    else:
        with pytest.raises(FileExistsError):
            receipt_pdf.print_page_to_pdf(Page(AGAIN), out)
    assert out.read_bytes() == (AGAIN if numbers else PDF)
    assert left_in(out.parent) == [out.name]


def test_a_page_that_left_while_it_printed_saves_nothing_and_removes_nothing(places):
    out, _ = places
    asked = []

    def left():
        asked.append(1)
        if len(asked) > 1:
            out.write_bytes(SOMEBODY_ELSES)
            raise ValueError("left")
    with pytest.raises(ValueError):
        receipt_pdf._print_checked(Page(), out, left)
    assert out.read_bytes() == SOMEBODY_ELSES
