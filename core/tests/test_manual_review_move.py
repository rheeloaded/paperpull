"""A file that takes a review name while a run is working keeps that name."""
import errno
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from paperpull_core import receipt_pdf, shared_folder
from paperpull_core.storage import unique_path


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    review = tmp_path / "review"
    review.mkdir()
    src = tmp_path / "file.pdf"
    src.write_bytes(b"the incoming file")
    return src, review / src.name


def drive(monkeypatch, src, kind):
    """Stand in only for operations the drive cannot do."""
    native = shared_folder._rename_refusing

    def rename(a, b, **kwargs):
        if a == src and kind.startswith("across"):
            raise OSError(errno.EXDEV, "different drives")
        if kind in ("links", "neither", "across without either"):
            raise OSError(errno.ENOTSUP, "no refusing rename")
        native(a, b, **kwargs)

    def no_links(*args):
        raise OSError(errno.ENOTSUP, "no hard links")

    if os.name == "nt" and kind in ("links", "neither", "across without either"):
        pytest.skip("the Windows rename refuses taken names")
    monkeypatch.setattr(shared_folder, "_rename_refusing", rename)
    if kind in ("neither", "across without either"):
        monkeypatch.setattr(os, "link", no_links)


@pytest.mark.parametrize("kind", ["native", "links", "neither", "across", "across without either"])
def test_a_name_taken_after_it_was_chosen_is_kept(files, monkeypatch, kind):
    src, dst = files
    drive(monkeypatch, src, kind)
    dst.write_bytes(b"first")
    chosen = unique_path(dst.parent, dst.name)
    chosen.write_bytes(b"arrived meanwhile")
    if kind in ("neither", "across without either"):
        with pytest.raises(shared_folder.ReviewMoveStopped):
            shared_folder.move_to_review(src, chosen, 259)
        assert src.read_bytes() == b"the incoming file"
        assert dst.read_bytes() == b"first" and chosen.read_bytes() == b"arrived meanwhile"
        assert set(dst.parent.iterdir()) == {dst, chosen}
        return
    kept = shared_folder.move_to_review(src, chosen, 259)
    assert kept.name == "file (3).pdf" and kept.read_bytes() == b"the incoming file"
    assert dst.read_bytes() == b"first" and chosen.read_bytes() == b"arrived meanwhile"
    assert not src.exists() and set(dst.parent.iterdir()) == {dst, chosen, kept}


def test_the_original_invoice_name_and_distinguisher_are_used_on_retry(files):
    src, dst = files
    wanted = "invoice.pdf"
    dst = dst.with_name(wanted)
    dst.write_bytes(b"another invoice")
    kept = shared_folder.move_to_review(src, dst, 259, filename=wanted, distinguisher="AB")
    assert kept == dst.with_name("invoice AB.pdf")
    assert kept.read_bytes() == b"the incoming file" and dst.read_bytes() == b"another invoice"


def test_an_exact_name_refuses_a_collision_and_keeps_the_source(files):
    src, dst = files
    dst.write_bytes(b"already here")
    with pytest.raises(FileExistsError):
        shared_folder.move_to_review(src, dst)
    assert src.read_bytes() == b"the incoming file" and dst.read_bytes() == b"already here"


@pytest.mark.parametrize("broken", [False, True])
def test_a_link_or_another_name_of_the_source_takes_the_destination_name(files, broken):
    src, dst = files
    if broken:
        if os.name == "nt":
            pytest.skip("making symbolic links needs a Windows privilege")
        dst.symlink_to("missing")
    else:
        os.link(src, dst)
    with pytest.raises(FileExistsError):
        shared_folder.move_to_review(src, dst)
    assert src.read_bytes() == b"the incoming file"
    assert dst.is_symlink() if broken else dst.samefile(src)


def test_a_locked_file_stays_and_the_copy_is_not_attempted(files, monkeypatch):
    src, dst = files

    def locked(*args):
        raise PermissionError(errno.EACCES, "locked")

    monkeypatch.setattr(shared_folder, "_rename_refusing", locked)
    with pytest.raises(PermissionError):
        shared_folder.move_to_review(src, dst, 259)
    assert src.read_bytes() == b"the incoming file" and not list(dst.parent.iterdir())


@pytest.mark.parametrize("reason", ["Windows read-only attribute", "macOS locked file",
                                    "append-only folder", "unwritable source folder"])
def test_a_move_across_drives_checks_for_a_known_delete_refusal(files, monkeypatch, reason):
    src, dst = files
    drive(monkeypatch, src, "across")
    if reason != "unwritable source folder":
        before = src.lstat()

        class ReadOnly:
            st_file_attributes = stat.FILE_ATTRIBUTE_READONLY if reason.startswith("Windows") else 0
            st_flags = stat.UF_IMMUTABLE if reason.startswith("macOS") else 0

            def __getattr__(self, name):
                return getattr(before, name)

        lstat = os.lstat
        monkeypatch.setattr(os, "lstat", lambda p: ReadOnly() if p == src else lstat(p))
        if reason == "append-only folder":
            original = os.stat
            monkeypatch.setattr(os, "stat", lambda p, **kw: SimpleNamespace(st_flags=stat.UF_APPEND)
                                if p == src.parent else original(p, **kw))
    else:
        if os.name == "nt":
            pytest.skip("POSIX directory permissions")
        access = os.access
        monkeypatch.setattr(os, "access", lambda p, mode, **kw:
                            False if p == src.parent and mode & os.W_OK else access(p, mode, **kw))

    def unexpected_copy(*args, **kwargs):
        pytest.fail("started copying a file that cannot be removed")

    monkeypatch.setattr(shared_folder, "_write_review_copy", unexpected_copy)
    with pytest.raises(PermissionError):
        shared_folder.move_to_review(src, dst)
    assert src.read_bytes() == b"the incoming file" and not list(dst.parent.iterdir())


@pytest.mark.parametrize("kind", ["links", "across"])
def test_a_failed_review_move_can_be_retried_on_the_server(files, monkeypatch, kind):
    src, dst = files
    drive(monkeypatch, src, kind)
    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    monkeypatch.setenv("APPS_ROOT", str(src.parent))
    unlink = os.unlink

    def locked(path, *a, **kw):
        if path == src:
            raise PermissionError(errno.EACCES, "locked")
        return unlink(path, *a, **kw)

    monkeypatch.setattr(os, "unlink", locked)
    with pytest.raises(PermissionError):
        shared_folder.move_to_review(src, dst)
    assert src.read_bytes() == b"the incoming file"
    assert not dst.exists()
    monkeypatch.setattr(os, "unlink", unlink)
    assert shared_folder.move_to_review(src, dst) == dst
    assert not src.exists() and dst.read_bytes() == b"the incoming file"


@pytest.mark.parametrize("kind", ["links", "across"])
def test_the_review_file_stays_if_unlink_succeeds_but_reports_failure(files, monkeypatch, kind):
    src, dst = files
    drive(monkeypatch, src, kind)
    unlink = os.unlink

    def lost_answer(path, *args, **kwargs):
        unlink(path, *args, **kwargs)
        if path == src:
            raise OSError(errno.EIO, "the drive lost its answer")

    monkeypatch.setattr(os, "unlink", lost_answer)
    assert shared_folder.move_to_review(src, dst) == dst
    assert not src.exists() and dst.read_bytes() == b"the incoming file"


def test_a_move_stops_when_the_drive_refuses_both_unlinks(files, monkeypatch):
    src, dst = files
    drive(monkeypatch, src, "links")
    unlink = os.unlink

    def locked(path, *args, **kwargs):
        if path in (src, dst):
            raise PermissionError(errno.EACCES, "locked")
        unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", locked)
    with pytest.raises(SystemExit, match="Check the source folder"):
        shared_folder.move_to_review(src, dst)
    assert src.samefile(dst) and src.read_bytes() == b"the incoming file"


@pytest.mark.parametrize("kind", ["native", "links", "across", "across with write-through"])
def test_a_review_move_that_lost_its_publish_answer_is_recognized(files, monkeypatch, kind):
    src, dst = files
    drive(monkeypatch, src, kind)
    operation = os.link if kind == "links" else shared_folder._rename_refusing
    if kind == "across with write-through":
        move = shared_folder._move_exclusive

        def write_through(source, target, staged, *, write_through=False, **kwargs):
            return move(source, target, staged, write_through=staged or write_through, **kwargs)

        monkeypatch.setattr(shared_folder, "_move_exclusive", write_through)

    def lost_answer(source, target, **kwargs):
        operation(source, target, **kwargs)
        if target == dst:
            raise OSError(errno.EIO, "the drive lost its answer")

    if kind == "links":
        monkeypatch.setattr(os, "link", lost_answer)
    else:
        monkeypatch.setattr(shared_folder, "_rename_refusing", lost_answer)
    assert shared_folder.move_to_review(src, dst) == dst
    assert dst.read_bytes() == b"the incoming file" and not src.exists()
    assert list(dst.parent.iterdir()) == [dst]


def test_a_move_stops_if_the_drive_cannot_report_what_it_published(files, monkeypatch):
    src, dst = files
    rename = shared_folder._rename_refusing
    lstat = os.lstat

    def lost_answer(source, target):
        rename(source, target)
        raise OSError(errno.EIO, "the drive lost its answer")

    def unreadable(path, *args, **kwargs):
        if path == dst:
            raise OSError(errno.EIO, "the drive did not answer")
        return lstat(path, *args, **kwargs)

    monkeypatch.setattr(shared_folder, "_rename_refusing", lost_answer)
    monkeypatch.setattr(os, "lstat", unreadable)
    with pytest.raises(SystemExit, match="Check the source folder"):
        shared_folder.move_to_review(src, dst)
    assert not src.exists() and dst.read_bytes() == b"the incoming file"


def test_a_move_finishes_if_only_the_empty_staging_folder_cannot_be_removed(files, monkeypatch):
    src, dst = files
    drive(monkeypatch, src, "across")
    rmdir = Path.rmdir

    def locked(folder):
        if folder.parent == dst.parent:
            raise PermissionError(errno.EACCES, "locked")
        rmdir(folder)

    monkeypatch.setattr(Path, "rmdir", locked)
    assert shared_folder.move_to_review(src, dst) == dst
    assert not src.exists() and dst.read_bytes() == b"the incoming file"
    (staging,) = [path for path in dst.parent.iterdir() if path != dst]
    assert staging.is_dir() and not list(staging.iterdir())


@pytest.mark.skipif(os.name == "nt", reason="Windows uses write-through publication")
@pytest.mark.parametrize("refused", [None, "file", "folder"])
def test_a_cross_drive_move_syncs_the_copy_and_folder_before_unlink(files, monkeypatch, refused):
    src, dst = files
    drive(monkeypatch, src, "across")
    sync, unlink = os.fsync, os.unlink
    synced = []

    def fsync(fd):
        checked = os.fstat(fd)
        kind = "folder" if stat.S_ISDIR(checked.st_mode) else "file"
        if kind == "folder":
            assert os.path.samestat(checked, dst.parent.stat())
            assert dst.read_bytes() == b"the incoming file"
        else:
            assert checked.st_size == src.stat().st_size
        assert src.exists()
        synced.append(kind)
        if kind == refused:
            raise OSError(errno.EIO, "sync refused")
        sync(fd)

    def remove(path, *args, **kwargs):
        if path == src:
            assert refused is None and synced == ["file", "folder"]
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "unlink", remove)
    if refused == "file":
        with pytest.raises(OSError):
            shared_folder.move_to_review(src, dst)
        assert synced == ["file"] and not list(dst.parent.iterdir())
    elif refused == "folder":
        with pytest.raises(shared_folder.ReviewMoveStopped):
            shared_folder.move_to_review(src, dst)
        assert synced == ["file", "folder"] and dst.read_bytes() == b"the incoming file"
    else:
        assert shared_folder.move_to_review(src, dst) == dst
        assert synced == ["file", "folder"] and dst.read_bytes() == b"the incoming file"
    assert src.exists() == (refused is not None)


def test_a_refused_cleanup_reports_the_untracked_review_copy(files, monkeypatch):
    src, dst = files
    drive(monkeypatch, src, "across")
    rename, unlink = shared_folder._rename_refusing, Path.unlink
    staged = []

    def arrived(part, target, **kwargs):
        if part != src:
            dst.write_bytes(b"another file arrived")
            staged.append(part)
        return rename(part, target, **kwargs)

    def locked(path, *args, **kwargs):
        if path in staged:
            raise PermissionError(errno.EACCES, "held open")
        return unlink(path, *args, **kwargs)

    monkeypatch.setattr(shared_folder, "_rename_refusing", arrived)
    monkeypatch.setattr(Path, "unlink", locked)
    with pytest.raises(shared_folder.ReviewMoveStopped, match="temporary copy.*Manual Review"):
        shared_folder.move_to_review(src, dst, 259)
    (left,) = staged
    assert src.read_bytes() == left.read_bytes() == b"the incoming file"
    assert dst.read_bytes() == b"another file arrived"


@pytest.mark.parametrize("kind", ["neither", "across without either"])
def test_a_plain_rename_cannot_replace_a_file_arriving_at_the_last_moment(
        files, monkeypatch, kind):
    src, dst = files
    drive(monkeypatch, src, kind)
    replace = os.replace

    def arrived(source, target):
        if target == dst:
            dst.write_bytes(b"a late arrival")
        replace(source, target)

    monkeypatch.setattr(os, "replace", arrived)
    with pytest.raises(SystemExit, match="drive cannot move a file into Manual Review safely"):
        shared_folder.move_to_review(src, dst)
    assert src.read_bytes() == b"the incoming file" and not list(dst.parent.iterdir())


@pytest.mark.parametrize("entry", ["symbolic link", "hard link", "directory", "pipe"])
def test_server_refuses_a_linked_or_nonregular_source(files, monkeypatch, entry):
    src, dst = files
    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    monkeypatch.setenv("APPS_ROOT", str(src.parent))
    other = src.with_name("other")
    src.rename(other)
    if entry == "symbolic link":
        if os.name == "nt":
            pytest.skip("making symbolic links needs a Windows privilege")
        src.symlink_to(other)
    elif entry == "hard link":
        os.link(other, src)
    elif entry == "directory":
        src.mkdir()
    else:
        if not hasattr(os, "mkfifo"):
            pytest.skip("no named pipes on this platform")
        os.mkfifo(src)
    with pytest.raises(OSError):
        shared_folder.move_to_review(src, dst, 259)
    assert os.path.lexists(src) and not dst.exists()
    assert other.read_bytes() == b"the incoming file"


@pytest.mark.parametrize("kind", ["across", "across without either"])
def test_the_copy_keeps_permissions_and_needs_no_longer_path(files, monkeypatch, kind):
    src, dst = files
    dst = dst.with_name("a.pdf")
    src.chmod(0o600)
    mode = stat.S_IMODE(src.stat().st_mode)
    drive(monkeypatch, src, kind)
    real = os.open

    def limited(path, *a, **kw):
        if len(os.fspath(path)) > len(str(dst)):
            raise OSError(errno.ENAMETOOLONG, "path too long")
        return real(path, *a, **kw)

    monkeypatch.setattr(os, "open", limited)
    if kind == "across without either":
        with pytest.raises(shared_folder.ReviewMoveStopped):
            shared_folder.move_to_review(src, dst)
        assert src.read_bytes() == b"the incoming file" and not list(dst.parent.iterdir())
        return
    assert shared_folder.move_to_review(src, dst) == dst
    assert dst.read_bytes() == b"the incoming file" and not src.exists()
    assert stat.S_IMODE(dst.stat().st_mode) == mode


def test_a_desktop_copy_preserves_flags_when_chflags_requires_a_path(files, monkeypatch):
    src, dst = files
    drive(monkeypatch, src, "across")
    original = src.stat()
    real_stat = os.stat
    flags = []

    def stat_with_flags(path, **kw):
        st = real_stat(path, **kw)
        if os.path.samestat(st, original):
            return SimpleNamespace(st_mode=st.st_mode, st_atime_ns=st.st_atime_ns,
                                   st_mtime_ns=st.st_mtime_ns, st_flags=stat.UF_NODUMP)
        return st

    def chflags(path, value, **kw):
        os.fspath(path)  # Like macOS chflags, refuse a file descriptor.
        flags.append(value)

    monkeypatch.setattr(os, "stat", stat_with_flags)
    monkeypatch.setattr(os, "chflags", chflags, raising=False)
    assert shared_folder.move_to_review(src, dst) == dst
    assert flags == [stat.UF_NODUMP] and dst.stat().st_mtime_ns == original.st_mtime_ns
    assert dst.read_bytes() == b"the incoming file" and not src.exists()


@pytest.mark.parametrize("copy_only", [False, True], ids=["cross-drive move", "held file"])
def test_a_share_with_only_plain_rename_never_opens_the_review_name_for_writing(
        files, monkeypatch, copy_only):
    src, dst = files
    drive(monkeypatch, src, "across without either")
    real_open = os.open

    def staged_only(path, flags, *args, **kwargs):
        if path == dst and flags & os.O_WRONLY:
            pytest.fail("a write failure here would leave a partial review file")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", staged_only)
    if copy_only:
        with pytest.raises(OSError) as error:
            shared_folder.move_to_review(src, dst, copy_only=True)
        assert error.value.errno == errno.ENOTSUP
        assert src.read_bytes() == b"the incoming file" and not list(dst.parent.iterdir())
    else:
        with pytest.raises(shared_folder.ReviewMoveStopped):
            shared_folder.move_to_review(src, dst)
        assert src.read_bytes() == b"the incoming file" and not list(dst.parent.iterdir())


@pytest.mark.parametrize("kind", ["across", "across without either"])
def test_an_arrival_during_the_copy_keeps_its_bytes_and_permissions(files, monkeypatch, kind):
    src, dst = files
    drive(monkeypatch, src, kind)
    write = shared_folder._write_review_copy

    def arrived(*args, **kwargs):
        copied = write(*args, **kwargs)
        if not dst.exists():
            dst.write_bytes(b"somebody else's file")
            dst.chmod(0o400)
        return copied

    monkeypatch.setattr(shared_folder, "_write_review_copy", arrived)
    refusal = FileExistsError if kind == "across" else shared_folder.ReviewMoveStopped
    with pytest.raises(refusal):
        shared_folder.move_to_review(src, dst)
    assert src.read_bytes() == b"the incoming file" and dst.read_bytes() == b"somebody else's file"
    assert not dst.stat().st_mode & stat.S_IWUSR


def test_a_short_copy_keeps_the_source_and_an_unrelated_destination(files, monkeypatch):
    src, dst = files
    drive(monkeypatch, src, "across")
    real = os.fdopen

    class ShortWrite:
        def __init__(self, fd, mode):
            self.file = real(fd, mode)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.file.close()

        def write(self, data):
            dst.write_bytes(b"arrived during the failed copy")
            return self.file.write(data[:1])

        def flush(self):
            self.file.flush()

    monkeypatch.setattr(os, "fdopen", ShortWrite)
    with pytest.raises(OSError):
        shared_folder.move_to_review(src, dst)
    assert src.read_bytes() == b"the incoming file"
    assert dst.read_bytes() == b"arrived during the failed copy" and list(dst.parent.iterdir()) == [dst]


@pytest.fixture
def share_without_subfolders(files, monkeypatch):
    mkdir = Path.mkdir

    def no_folder(folder, *args, **kwargs):
        if folder.parent == files[1].parent:
            raise PermissionError(errno.EACCES, "cannot make a subfolder")
        return mkdir(folder, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", no_folder)
    return files


@pytest.mark.parametrize("copy_only", [True, False], ids=["held file", "cross-drive move"])
def test_a_partial_copy_leaves_no_review_file_when_subfolders_are_refused(
        share_without_subfolders, monkeypatch, copy_only):
    src, dst = share_without_subfolders
    drive(monkeypatch, src, "across")
    read = shared_folder.open_to_read

    def broken_read(*args):
        f = read(*args)
        original = f.read

        def partial(size):
            if f.tell():
                raise OSError(errno.EIO, "read failed")
            return original(1)
        f.read = partial
        return f

    monkeypatch.setattr(shared_folder, "open_to_read", broken_read)
    with pytest.raises(OSError) as error:
        shared_folder.move_to_review(src, dst, copy_only=copy_only)
    assert error.value.errno == errno.EIO
    assert src.read_bytes() == b"the incoming file" and not list(dst.parent.iterdir())


def test_a_share_without_subfolders_publishes_only_a_finished_copy(
        share_without_subfolders, monkeypatch):
    src, dst = share_without_subfolders
    open_file = os.open
    occupied = []

    def claimed(path, flags, *args, **kwargs):
        if flags & os.O_EXCL:
            assert path != dst and path.parent == dst.parent and len(path.name) <= len(dst.name)
            if not occupied:
                path.write_bytes(b"already here")
                occupied.append(path)
        return open_file(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", claimed)
    assert shared_folder.move_to_review(src, dst, copy_only=True) == dst
    assert dst.read_bytes() == src.read_bytes() == b"the incoming file"
    assert occupied[0].read_bytes() == b"already here"
    assert set(dst.parent.iterdir()) == {dst, occupied[0]}


def test_a_held_file_stays_on_a_share_without_subfolders_or_exclusive_publish(
        share_without_subfolders, monkeypatch):
    src, dst = share_without_subfolders
    drive(monkeypatch, src, "across without either")

    with pytest.raises(OSError) as error:
        shared_folder.move_to_review(src, dst, copy_only=True)
    assert error.value.errno == errno.ENOTSUP
    assert src.read_bytes() == b"the incoming file" and not list(dst.parent.iterdir())


@pytest.mark.parametrize("arrival", [False, True], ids=["free name", "taken during copy"])
def test_an_archive_stays_on_a_file_only_share_with_plain_rename(
        share_without_subfolders, monkeypatch, arrival):
    src, dst = share_without_subfolders
    archive = dst.with_suffix(".zip")
    drive(monkeypatch, src, "across without either")
    write = shared_folder._write_review_copy

    def staged(*args, **kwargs):
        copied = write(*args, **kwargs)
        if arrival and not archive.exists():
            archive.write_bytes(b"another archive")
        return copied

    monkeypatch.setattr(shared_folder, "_write_review_copy", staged)
    with pytest.raises(shared_folder.ReviewMoveStopped):
        receipt_pdf._set_aside(src, archive.parent)
    assert src.read_bytes() == b"the incoming file"
    if arrival:
        assert archive.read_bytes() == b"another archive"
    assert set(archive.parent.iterdir()) == ({archive} if arrival else set())


def test_a_reused_source_is_left_after_a_checked_copy(files, monkeypatch):
    src, dst = files
    drive(monkeypatch, src, "across")
    move = shared_folder._move_exclusive

    def reused(a, b, staged, **kwargs):
        moved = move(a, b, staged, **kwargs)
        if b == dst and moved:
            later = src.with_name("next")
            later.write_bytes(b"later file")
            later.replace(src)
        return moved

    monkeypatch.setattr(shared_folder, "_move_exclusive", reused)
    with pytest.raises(OSError):
        shared_folder.move_to_review(src, dst)
    assert dst.read_bytes() == b"the incoming file" and src.read_bytes() == b"later file"


def test_the_archive_move_checks_a_name_taken_after_the_zip_comparison(files, monkeypatch):
    src, dst = files
    archive = dst.with_suffix(".zip")
    exists = os.path.lexists

    def arrived(path):
        taken = exists(path)
        if path == archive and not taken:
            archive.write_bytes(b"a different archive")
        return taken

    monkeypatch.setattr(os.path, "lexists", arrived)
    kept = receipt_pdf._set_aside(src, dst.parent)
    assert archive.read_bytes() == b"a different archive"
    assert kept == archive.with_name("file (2).zip") and kept.read_bytes() == b"the incoming file"


def test_an_archive_already_at_its_review_name_is_kept(files):
    src, dst = files
    archived = dst.with_suffix(".zip")
    src.rename(archived)
    assert receipt_pdf._set_aside(archived, dst.parent) == archived
    assert archived.read_bytes() == b"the incoming file"


def test_another_file_at_the_source_is_left_if_a_hard_link_was_made(files, monkeypatch):
    src, dst = files
    drive(monkeypatch, src, "links")
    link = os.link

    def reused(source, target):
        link(source, target)
        later = src.with_name("later")
        later.write_bytes(b"later file")
        later.replace(src)

    monkeypatch.setattr(os, "link", reused)
    with pytest.raises(shared_folder.ReviewSourceChanged) as changed:
        shared_folder.move_to_review(src, dst)
    assert changed.value.kept == dst
    assert src.read_bytes() == b"later file" and dst.read_bytes() == b"the incoming file"


def test_a_copy_that_lost_its_name_leaves_the_source(files, monkeypatch):
    src, dst = files
    drive(monkeypatch, src, "across")
    move = shared_folder._move_exclusive

    def replaced(a, b, staged, **kwargs):
        moved = move(a, b, staged, **kwargs)
        if moved:
            other = dst.with_name("other")
            other.write_bytes(b"new occupant")
            other.replace(dst)
        return moved

    monkeypatch.setattr(shared_folder, "_move_exclusive", replaced)
    with pytest.raises(OSError):
        shared_folder.move_to_review(src, dst)
    assert src.read_bytes() == b"the incoming file" and dst.read_bytes() == b"new occupant"


def test_the_copy_of_a_held_file_uses_a_free_name_and_leaves_the_original(files):
    src, dst = files
    dst.write_bytes(b"already kept")
    kept = shared_folder.move_to_review(src, dst, 259, copy_only=True)
    assert kept.name == "file (2).pdf" and kept.read_bytes() == src.read_bytes()
    assert dst.read_bytes() == b"already kept"


def test_the_size_limit_on_the_copy_of_a_held_file_still_stops_cleanup(files, monkeypatch):
    src, dst = files
    monkeypatch.setattr(shared_folder, "READ_LIMIT", 1)
    with pytest.raises(ValueError):
        shared_folder.move_to_review(src, dst, 259, copy_only=True)
    assert src.read_bytes() == b"the incoming file" and not dst.exists()


def test_a_file_we_did_not_create_is_never_cleaned_up_after_a_copy_failure(files, monkeypatch):
    src, dst = files
    drive(monkeypatch, src, "across")
    open_file = os.open
    arrived = []

    def occupied(path, flags, *args, **kwargs):
        if flags & os.O_EXCL and path.parent.parent == dst.parent:
            path.write_bytes(b"somebody else's file")
            arrived.append(path)
        return open_file(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", occupied)
    with pytest.raises(OSError):
        shared_folder.move_to_review(src, dst)
    assert src.read_bytes() == b"the incoming file" and not dst.exists()
    assert arrived[0].read_bytes() == b"somebody else's file"


@pytest.mark.parametrize("changed", ["source", "review copy"])
def test_archive_deduplication_only_removes_the_source_it_compared(files, monkeypatch, changed):
    src, dst = files
    archive = dst.with_suffix(".zip")
    archive.write_bytes(src.read_bytes())
    compare = receipt_pdf._same_archive

    def swapped(a, b):
        same = compare(a, b)
        if same:
            new = src.with_name("later")
            new.write_bytes(b"a later file")
            new.replace(src if changed == "source" else archive)
        return same

    monkeypatch.setattr(receipt_pdf, "_same_archive", swapped)
    kept = receipt_pdf._set_aside(src, dst.parent)
    if changed == "source":
        assert kept is None and src.read_bytes() == b"a later file"
        assert archive.read_bytes() == b"the incoming file"
    else:
        assert archive.read_bytes() == b"a later file"
        assert kept == archive.with_name("file (2).zip") and kept.read_bytes() == b"the incoming file"


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_a_server_copy_stays_a_data_file_owned_by_the_run(files, monkeypatch):
    src, dst = files
    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    monkeypatch.setenv("APPS_ROOT", str(src.parent))
    src.chmod(0o4700)
    drive(monkeypatch, src, "across")
    kept = shared_folder.move_to_review(src, dst)
    assert kept.read_bytes() == b"the incoming file"
    assert stat.S_IMODE(kept.stat().st_mode) == 0o600 and not src.exists()


@pytest.mark.skipif(os.name == "nt", reason="creating symbolic links needs a Windows privilege")
@pytest.mark.parametrize("kind", ["links", "across"])
def test_a_desktop_move_carries_the_symbolic_link_itself(files, monkeypatch, kind):
    src, dst = files
    other = src.with_name("original")
    src.rename(other)
    src.symlink_to(other)
    drive(monkeypatch, src, kind)
    link = os.link

    def link_as_requested(a, b, *, follow_symlinks=True):
        link(a.resolve() if follow_symlinks else a, b, follow_symlinks=False)
    monkeypatch.setattr(os, "link", link_as_requested)
    assert shared_folder.move_to_review(src, dst) == dst
    assert dst.is_symlink() and dst.readlink() == other and not os.path.lexists(src)
    assert other.read_bytes() == b"the incoming file"


@pytest.mark.parametrize("err", [errno.EACCES, errno.EROFS, errno.EINVAL, errno.ENOTSUP])
def test_a_share_that_refuses_folders_in_any_way_still_takes_the_copy(files, monkeypatch, err):
    """A share can refuse a new folder with any of several errors, and the
    copy then goes the way of a share that allows files only."""
    src, dst = files
    drive(monkeypatch, src, "across")
    real = Path.mkdir

    def refuse(self, *a, **kw):
        if self.parent == dst.parent:
            raise OSError(err, "no folders here")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "mkdir", refuse)
    assert shared_folder.move_to_review(src, dst) == dst
    assert dst.read_bytes() == b"the incoming file" and not src.exists()
