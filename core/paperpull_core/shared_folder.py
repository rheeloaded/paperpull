"""PaperPull Server's data folder, which other people may write.

On PaperPull Server every provider's folder lives in the data folder,
APPS_ROOT (/data), often a shared folder that other people on the network
can write to, and some shares let them leave a link there, a folder or a
file name that leads somewhere else. The container's user also owns
/config, where the server's password is kept, and /profiles, where every
signed-in browser profile is kept, so a write that followed a link out of
the data folder could land in either.

So on the server a run checks, where it writes, that the folder it writes
into is still inside the data folder once its links are followed, and a
write to a fixed or guessable name opens the file in a way that never
writes through a link left at that name. Off the server every function
here does exactly what the plain call it stands for does.
"""
from __future__ import annotations

import errno
import hashlib
import logging
import os
import shutil
import stat
import sys
from contextlib import ExitStack, contextmanager
from pathlib import Path

log = logging.getLogger("paperpull.shared_folder")


class LeadsOut(SystemExit):
    """A write PaperPull Server refused, since it would have gone through a
    link out of the data folder. A SystemExit, so it ends the run with its
    sentence rather than be taken for one failed document."""


def on_server() -> bool:
    return os.environ.get("PAPERPULL_SERVER") == "1"


def _named_root() -> str:
    return os.environ.get("APPS_ROOT") or "/data"


def data_folder() -> str:
    """The data folder, where its own links lead."""
    return os.path.realpath(_named_root())


def _within(path: str, root: str) -> bool:
    path, root = os.path.normcase(path), os.path.normcase(root)
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:
        return False


def leads_out(path) -> bool:
    """Whether a path named inside the data folder leads out of it once its
    links are followed, a link on the way to it included. A path named
    elsewhere, a browser profile or a temporary folder, is not one this
    module looks after, so it answers False for those."""
    named = os.path.abspath(path)
    data = data_folder()
    if not (_within(named, os.path.abspath(_named_root())) or _within(named, data)):
        return False
    return not _within(os.path.realpath(path), data)


def _refuse(path, how: str, doing: str = "writing") -> None:
    raise LeadsOut(
        "%s %s. On PaperPull Server a run never goes through a link it finds where it "
        "writes in the shared folder, so this run stopped before %s there. Someone who "
        "can write to the shared folder may have left the link. Remove it, and run again."
        % (path, how, doing))


def hold(path) -> None:
    """On the server, stop the run unless the folder or file it names, once
    its links are followed, is still where it was named, inside the data
    folder. Call it before a folder is made or written into, since making a
    folder through a link makes it outside."""
    if on_server() and leads_out(path):
        _refuse(path, "leads outside %s, the data folder, through a link" % data_folder())


def _is_link(path, st) -> bool:
    if stat.S_ISLNK(st.st_mode):
        return True
    junction = getattr(os.path, "isjunction", None)
    return bool(junction and junction(path))


def _a_link_at(path) -> bool:
    """Whether a name is a link or a junction, never what it leads to."""
    try:
        return _is_link(path, os.lstat(path))
    except OSError:
        return False


def linked(path) -> bool:
    """Whether a name is a link, a junction or a second name of another
    file, a hard link. A name with nothing there is none of them."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    return _is_link(path, st) or (stat.S_ISREG(st.st_mode) and st.st_nlink > 1)


_NOT_PLAIN = "is a link or a second name of another file"


def _open_plain(path, flags: int, doing: str) -> int:
    """An open file descriptor on a plain file of its own at path, never one
    reached through a link at that name. On Linux and macOS the open itself
    refuses a link (O_NOFOLLOW). Windows has no such flag, so there a link
    at the name is looked for before the open. Either way the file opened
    has to be a plain file with no second name, a hard link."""
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        before = None
    if before is not None and (_is_link(path, before) or not stat.S_ISREG(before.st_mode)
                               or before.st_nlink > 1):
        _refuse(path, _NOT_PLAIN, doing)
    try:
        # O_NONBLOCK as well, since a named pipe left at the name after the
        # look above would hold the open for good. On a plain file it
        # changes nothing.
        fd = os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
                     | getattr(os, "O_NONBLOCK", 0), 0o666)
    except OSError as e:
        if e.errno == errno.ELOOP:
            _refuse(path, _NOT_PLAIN, doing)
        raise
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or opened.st_nlink > 1:
            _refuse(path, _NOT_PLAIN, doing)
    except BaseException:
        os.close(fd)
        raise
    return fd


def open_to_write(path, mode: str = "w", encoding=None, newline=None):
    """open(path, mode) for "w", "a", "wb" or "ab". On the server the folder
    is held first and the file is opened by _open_plain, so a link left at
    its name is never written through, and it is emptied for "w" only once
    it is known to be the file's own."""
    if not on_server():
        return open(path, mode, encoding=encoding, newline=newline)
    if mode not in ("w", "a", "wb", "ab"):
        raise ValueError("open_to_write takes w, a, wb or ab, not %r" % mode)
    path = Path(path)
    hold(path.parent)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_APPEND if mode.startswith("a") else 0)
    fd = _open_plain(path, flags, "writing")
    try:
        if mode.startswith("w"):
            os.ftruncate(fd, 0)
        return os.fdopen(fd, mode, encoding=encoding, newline=newline)
    except BaseException:
        os.close(fd)
        raise


def open_to_read(path, mode: str = "r", encoding=None, newline=None):
    """open(path, mode) for "r" or "rb". On the server the file is opened by
    _open_plain, for a file a run reads and then writes back into the
    shared folder, its records or its index, where what a link led to would
    be copied in."""
    if not on_server():
        return open(path, mode, encoding=encoding, newline=newline)
    if mode not in ("r", "rb"):
        raise ValueError("open_to_read takes r or rb, not %r" % mode)
    path = Path(path)
    hold(path.parent)
    fd = _open_plain(path, os.O_RDONLY, "reading")
    try:
        return os.fdopen(fd, mode, encoding=encoding, newline=newline)
    except BaseException:
        os.close(fd)
        raise


# The most read_plain reads. A history of years of documents is a few
# megabytes.
READ_LIMIT = 256 * 1024 * 1024


def read_plain(path, limit: int = READ_LIMIT) -> bytes:
    """The bytes of a plain file at path, for the control panel and the
    tools it runs, which read files of the shared folder that a run wrote.
    Never a named pipe or a device, whose open or read waits for good and
    would hold the panel's thread, on either edition. On PaperPull Server
    never through a link at its name either, and never a file with a second
    name, a hard link, since what either leads to, the server's password
    file among them, would be copied into a spreadsheet, a history or an
    answer. Linux refuses the link in the open itself (O_NOFOLLOW). The
    desktop's folders are the person's alone, and a link there, to a synced
    folder say, is read as it always was. OSError for any of that, never
    the LeadsOut a run stops on, since the panel answers it and goes on.
    ValueError past limit."""
    server = on_server()
    before = os.lstat(path) if server else os.stat(path)
    if not stat.S_ISREG(before.st_mode) or (server and _is_link(path, before)):
        raise OSError(errno.EINVAL, "not a plain file of its own", str(path))
    # O_NONBLOCK on the server alone, since a named pipe is what someone on the share
    # can leave there, and the desktop's files can be cloud placeholders a
    # non-blocking open has not been tried on.
    flags = (os.O_RDONLY | getattr(os, "O_BINARY", 0)
             | ((getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)) if server else 0))
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or (server and st.st_nlink > 1):
            raise OSError(errno.EINVAL, "not a plain file of its own", str(path))
        parts, got = [], 0
        # The first read is the size the file says, so a small file is one
        # read of its own size, never a buffer of the limit's.
        want = min(st.st_size, limit) + 1
        while True:
            piece = os.read(fd, want)
            if not piece:
                break
            got += len(piece)
            if got > limit:
                raise ValueError("%s is larger than %d bytes" % (path, limit))
            parts.append(piece)
            want = 1 << 20
        return b"".join(parts)
    finally:
        os.close(fd)


# The errors Python 3.12's Path.exists() answers False for rather than raises.
_NOT_THERE = (errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP)
# Windows' "cannot move the file to a different disk drive", which Python
# reads as EXDEV too, named here should a version not.
_NOT_SAME_DEVICE = 17
# Not ready, an invalid name, a name that cannot be resolved, which 3.12's
# pathlib answers False for on Windows as well (_IGNORED_WINERRORS).
_NOT_THERE_ON_WINDOWS = (21, 123, 1921)


def not_there(error: OSError) -> bool:
    """Whether a stat's error says the file is not there, as Python 3.12's
    exists() read it, rather than that it could not be looked at. 3.12
    raised the others from exists(), and 3.14 answers False for every one,
    so a caller that stats and sorts the error here answers the same on
    every Python (validate_pdf, renaming.plan)."""
    return (error.errno in _NOT_THERE
            or getattr(error, "winerror", None) in _NOT_THERE_ON_WINDOWS)


def path_text(value) -> str:
    """The text of a path a record, an index row or a listing holds, and ""
    for anything that is not text or a path. A hand edit or a damaged file
    can leave a number, a list or a mapping where a path belongs, which
    names no file (a bug hunt of 2026-11-14)."""
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    return value if isinstance(value, str) else ""


def file_there(path) -> bool:
    """Whether path names a file that is there, asked so it never raises.
    Python 3.12's Path.is_file() and exists() raise for a file in a folder
    the run may not search, and a run asking about a path a record, an
    index row or a listing named ended there (a bug hunt of 2026-11-14).
    Such a file, and a path that is not text, count as not there."""
    path = path_text(path)
    if not path:
        return False
    try:
        return Path(path).is_file()
    except (OSError, ValueError):
        return False


def read_text(path, encoding: str = "utf-8", errors: str = "strict",
              limit: int = READ_LIMIT) -> str:
    """read_plain, as text."""
    return read_plain(path, limit).decode(encoding, errors)


def write_whole(path, data) -> None:
    """Text or bytes written to path whole, as a new file of its own beside
    it under a name nobody can guess, opened so it can never be anything
    already there (O_EXCL), then moved into the name's place. A link left at
    the name is replaced, never written through, and a file half written
    is never at the name. The same on both editions, in place of a fixed
    temporary name, x.tmp or x.trimming, at which someone on the share
    could leave a link (a private report of 2026-11-10). OSError when it
    cannot be written, and on the server LeadsOut when the folder leads out
    of the data folder."""
    path = Path(path)
    if on_server():
        hold(path.parent)
    # Eight characters nobody can guess, kept short, since the name is
    # longer than the file's own and Windows refuses a path past 259.
    tmp = path.with_name(".%s.%s.part" % (path.name, os.urandom(4).hex()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_BINARY", 0), 0o666)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def move(src, dst) -> None:
    """shutil.move(src, dst) for a file. On the server a link left at dst
    is replaced, never followed, where shutil.move moved the file into the
    folder a link there led to, or copied it through one to wherever it led
    when the two were on different drives (a private report of 2026-11-10).
    Across drives the file is read as a plain file of its own and written
    whole (write_whole). LeadsOut when dst's folder leads out of the data
    folder, OSError when it cannot be moved, FileExistsError at a name
    refused to this run (name_taken)."""
    if name_taken(dst):
        raise _name_is_taken()
    if not on_server():
        # A rename first. shutil.move copies and then deletes whenever its
        # rename fails, and a file another program held open, a sync client
        # say, was then copied into place and could not be taken away, so
        # the caller counted it not moved and the next run saved it a second
        # time (a release review of 2026-11-15). The copy is for another
        # drive alone, which a rename cannot reach.
        try:
            os.replace(src, dst)
            return
        except OSError as e:
            if e.errno != errno.EXDEV and getattr(e, "winerror", None) != _NOT_SAME_DEVICE:
                raise
        shutil.move(str(src), str(dst))
        return
    dst = Path(dst)
    hold(dst.parent)
    # The file moved has to be a plain file of its own too, never a link,
    # which a same-drive move would carry into place as a link.
    st = os.lstat(src)
    if _is_link(src, st) or not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
        raise OSError(errno.EINVAL, "not a plain file of its own", str(src))
    try:
        os.replace(src, dst)
        return
    except OSError as e:
        if e.errno != errno.EXDEV:
            if not _a_link_at(dst):
                raise
            # Windows refuses a rename onto a link to a folder, which Linux
            # replaces as it would a file, so there the link goes first. Only
            # the link goes, never what it leads to (CI of 2026-11-15).
            os.unlink(dst)
            os.replace(src, dst)
            return
    try:
        data = read_plain(src)
    except ValueError as e:
        raise OSError(errno.EFBIG, str(e), str(src)) from e
    write_whole(dst, data)
    os.remove(src)


# What a system or a drive answers when it has no rename that refuses a name
# already taken. A container's rules can answer EPERM for a call they leave out.
_NO_SUCH_RENAME = (errno.EINVAL, errno.ENOSYS, errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP)
# The same for a hard link, which a folder's rights can refuse too.
_NO_SUCH_LINK = (*_NO_SUCH_RENAME, errno.EACCES)
_AT_FDCWD = -100            # linux/fcntl.h
_RENAME_NOREPLACE = 1       # linux/fs.h
_RENAME_EXCL = 4            # macOS, sys/stdio.h
_MOVEFILE_WRITE_THROUGH = 8   # Windows, winbase.h


def _rename_refusing(src, dst, *, write_through=False) -> None:
    """A rename in one step that refuses a name already taken, with
    FileExistsError. Windows' own rename is one. Linux and macOS have a call
    for it that Python does not offer, so the C library is asked. OSError
    with one of _NO_SUCH_RENAME where there is none, NFS among them."""
    if os.name == "nt":
        # Windows refuses a name another file has, but moves a file onto a
        # second name of its own, a hard link, as if the name were free.
        # A name that differs only in case is the file's own and is moved.
        if (os.path.normcase(os.path.abspath(src)) != os.path.normcase(os.path.abspath(dst))
                and _second_name(src, dst)):
            raise FileExistsError(errno.EEXIST, "a file has that name", str(dst))
        if write_through:
            # Windows cannot fsync a directory descriptor. Publish the
            # staged copy with a rename that waits for the disk instead.
            import ctypes
            source, target = os.fsdecode(src), os.fsdecode(dst)
            if "\0" in source or "\0" in target:
                raise ValueError("embedded null byte")
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            if not kernel.MoveFileExW(ctypes.c_wchar_p(source), ctypes.c_wchar_p(target),
                                      _MOVEFILE_WRITE_THROUGH):
                raise ctypes.WinError(ctypes.get_last_error())
        else:
            os.rename(src, dst)
        return
    source, target = os.fsencode(src), os.fsencode(dst)
    if b"\0" in source or b"\0" in target:
        # The C library would read only what is before it, another name.
        raise ValueError("embedded null byte")
    try:
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if sys.platform == "darwin":
            call, at, flag = libc.renamex_np, (), ctypes.c_uint(_RENAME_EXCL)
        else:
            call, at, flag = libc.renameat2, (_AT_FDCWD,), ctypes.c_uint(_RENAME_NOREPLACE)
    except (ImportError, OSError, AttributeError, TypeError):
        raise OSError(errno.ENOSYS, "no rename that refuses a taken name") from None
    if call(*at, ctypes.c_char_p(source),
            *at, ctypes.c_char_p(target), flag) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(src), None, str(dst))


def move_new(src, dst, *, staged=True, strict=False, review=False) -> None:
    """Move a file to a name on the same drive that nothing has, and never
    over a file that has it. FileExistsError when something does, and any
    other OSError when it cannot be moved. The file stays at src then. A staged
    source is a temporary name its caller cleans up, as delivery's is.
    Review moves pass staged=False so a failure to remove src is reported,
    and review=True so they stop when the drive cannot move to a free name
    in one operation or give the file a second name.

    A drive gets the first of three ways it has. A rename that refuses a
    taken name (_rename_refusing), which a program watching the folder sees
    as a file moved in. A second name, a hard link, and the first one taken
    away (_link_new), for NFS and others whose rename only replaces. A
    review move on a drive with neither stops (ReviewMoveStopped). With
    strict=True such a drive leaves the file where it was. Otherwise the
    name is looked at and the file moved straight after. A saved file can
    also move to another spelling of its own name that differs only in
    case. A file that comes in the instant between the check and the move
    is replaced, and such a drive offers nothing that would close it."""
    if _move_exclusive(src, dst, staged, review=review):
        return
    if review:
        raise ReviewMoveStopped(_NO_SAFE_REVIEW_MOVE)
    if strict:
        raise OSError(errno.ENOTSUP, "no move that refuses a taken name")
    try:
        # Not lexists, which calls a name free when the drive did not answer.
        there = os.lstat(dst)
    except FileNotFoundError:
        pass
    else:
        if (staged or os.path.abspath(src).casefold() != os.path.abspath(dst).casefold()
                or not there.st_ino or not os.path.samestat(os.lstat(src), there)):
            raise FileExistsError(errno.EEXIST, "a file has that name", str(dst))
    os.replace(src, dst)


def _move_exclusive(src, dst, staged, *, write_through=False, review=False) -> bool:
    """Move or raise, or False if neither exclusive operation is available."""
    try:
        if write_through:
            _rename_refusing(src, dst, write_through=True)
        else:
            _rename_refusing(src, dst)
        return True
    except OSError as e:
        if isinstance(e, FileExistsError) or os.name == "nt" or e.errno not in _NO_SUCH_RENAME:
            raise
    return _link_new(src, dst, staged, review=review)


class ReviewSourceChanged(OSError):
    """The source is no longer the file to move. A checked copy may already be in review."""

    def __init__(self, kept=None):
        super().__init__(errno.EIO, "the source changed during the move to Manual Review")
        self.kept = kept


class ReviewMoveStopped(SystemExit):
    """Stop the run so a caller cannot retry or discard a file after this failure."""


_NO_SAFE_REVIEW_MOVE = (
    "This drive cannot move a file into Manual Review safely. The source was left in place."
)
_UNCERTAIN_REVIEW_MOVE = (
    "The drive refused to finish a move into Manual Review. Check the source "
    "folder and Manual Review before trying again."
)


def _review_stat(path):
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _same_review_file(before, current):
    return (current is not None and os.path.samestat(before, current)
            and before.st_size == current.st_size and before.st_mtime_ns == current.st_mtime_ns)


def _finish_review_move(src, dst, before, copied):
    """Remove the checked source or give back the name this move took."""
    try:
        current = _review_stat(src)
        installed = _review_stat(dst)
    except OSError:
        raise ReviewMoveStopped(_UNCERTAIN_REVIEW_MOVE) from None
    if not _same_review_file(copied, installed):
        raise OSError(errno.EIO, "the review file changed")
    if current is None:
        return
    if not _same_review_file(before, current):
        raise ReviewSourceChanged(dst)
    # A drive offers no unlink that also checks the file's identity.
    try:
        os.unlink(src)
    except OSError as error:
        try:
            current = _review_stat(src)
            kept = _same_review_file(copied, _review_stat(dst))
            if kept and _same_review_file(before, current):
                os.unlink(dst)
        except OSError:
            raise ReviewMoveStopped(_UNCERTAIN_REVIEW_MOVE) from None
        # The drive can remove the source and lose its answer.
        if kept and current is None:
            return
        if not _same_review_file(before, current):
            raise ReviewSourceChanged(dst if kept else None) from None
        raise error


def _link_new(src, dst, staged, review=False) -> bool:
    """Give the file at src the name dst as well and take src away, or False
    when the drive makes no links. Any other failure is raised, since a
    drive that only lost its answer does have them. The name is never empty and never
    replaced. A watcher sees a file created, whole from the start, and not
    one moved in or written, so one that waits for either of those finds it
    only when it looks through the folder again. A review move finishes
    through _finish_review_move. Another unstaged move, Rename's refile,
    raises an OSError its caller handles, as before (review)."""
    before = os.lstat(src) if review else None
    try:
        # A desktop review move carries a symbolic link itself, as rename does.
        options = {"follow_symlinks": False} if not staged and os.path.islink(src) else {}
        os.link(src, dst, **options)
    except OSError as e:
        # A network drive can make the link and lose the answer. It then
        # gives an error, or asks again and is told the name is taken, by
        # this very file.
        if review:
            lost = before.st_nlink > 1 or not _second_name(src, dst)
        else:
            lost = not staged or not _second_name(src, dst)
        if lost:
            if e.errno in _NO_SUCH_LINK:
                return False
            raise
    if review:
        _finish_review_move(src, dst, before, before)
        return True
    if not staged and not os.path.samestat(os.lstat(src), os.lstat(dst)):
        raise ReviewSourceChanged()
    try:
        os.unlink(src)
    except OSError:
        # A caller that staged the file cleans up its private source.
        if not staged:
            raise
    return True


def _second_name(src, dst) -> bool:
    """Whether dst is a hard link to the file at src."""
    try:
        there, ours = os.lstat(dst), os.lstat(src)
    except OSError:
        return False
    return bool(there.st_ino) and there.st_nlink > 1 and os.path.samestat(there, ours)


def move_to_review(source: Path, target: Path, max_path_length=None, *, filename=None,
                   distinguisher="", copy_only=False) -> Path:
    """Move to the chosen review name. If it was taken meanwhile, ask for
    the next name by the original rule. Without a length, raise the
    collision so the ZIP caller can compare archives and choose its name.
    With copy_only, leave the checked source in place."""
    from .storage import unique_path

    source, target = Path(source), Path(target)
    if name_taken(source):
        # A second print was refused, and the file there is somebody else's.
        raise ReviewSourceChanged()
    hold(target.parent)
    hold(source.parent)
    taken = set()
    before = None
    try:
        before = _review_stat(source)
        if before is None:
            raise ReviewSourceChanged()
        while True:
            current = _review_stat(source) if taken else before
            if not _same_review_file(before, current):
                raise ReviewSourceChanged()
            if on_server() and (_is_link(source, current) or not stat.S_ISREG(current.st_mode)
                                or current.st_nlink > 1):
                raise OSError(errno.EINVAL, "not a plain file of its own")
            try:
                if not copy_only:
                    try:
                        move_new(source, target, staged=False, review=True)
                        return target
                    except ReviewSourceChanged:
                        raise
                    except OSError as e:
                        # A rename can succeed on the drive while the caller
                        # gets an error. Check what is there before retrying.
                        try:
                            remaining = _review_stat(source)
                            changed = not _same_review_file(before, remaining)
                            kept = changed and _same_review_file(before, _review_stat(target))
                        except OSError:
                            raise ReviewMoveStopped(_UNCERTAIN_REVIEW_MOVE) from None
                        if changed:
                            if kept and remaining is None:
                                return target
                            raise ReviewSourceChanged(target if kept else None) from None
                        if e.errno != errno.EXDEV and getattr(e, "winerror", None) != _NOT_SAME_DEVICE:
                            raise
                    _check_review_removal(source, current)
                _copy_review_file(source, target, before, copy_only=copy_only)
                return target
            except FileExistsError:
                if max_path_length is None:
                    raise
                taken.add(target.name)
                target = unique_path(target.parent, str(filename or source.name), max_path_length,
                                     distinguisher=distinguisher, held=taken)
    except ReviewSourceChanged:
        raise
    except OSError as e:
        try:
            remaining = _review_stat(source)
        except OSError:
            remaining = None
        if before is None or not _same_review_file(before, remaining):
            raise ReviewSourceChanged() from None
        raise OSError(e.errno, "could not put the file in Manual Review") from None


def _check_review_removal(src, before):
    """Refuse a known delete failure before copying to another drive."""
    if getattr(before, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_READONLY:
        raise PermissionError(errno.EACCES, "the review source is read-only")
    if hasattr(before, "st_flags"):
        # On macOS, Finder's Locked checkbox sets the immutable flag.
        flags = before.st_flags | getattr(src.parent.stat(), "st_flags", 0)
        if flags & (stat.UF_IMMUTABLE | stat.SF_IMMUTABLE | stat.UF_APPEND | stat.SF_APPEND):
            raise PermissionError(errno.EACCES, "the review source cannot be removed")
    if os.name == "posix" and not os.access(src.parent, os.W_OK | os.X_OK,
                                            effective_ids=os.access in os.supports_effective_ids):
        raise PermissionError(errno.EACCES, "the review source folder refuses removal")


def _copy_review_file(src: Path, dst: Path, before, *, copy_only: bool) -> None:
    """Publish a checked copy. Keep the source through every copy failure."""
    server = on_server()
    keep_metadata = not server and not copy_only
    follow_source = copy_only and not server and stat.S_ISLNK(before.st_mode)
    if follow_source:
        before = os.stat(src)
    if stat.S_ISLNK(before.st_mode) and not server and not copy_only:
        # shutil.move carries the link itself to the new drive.
        os.symlink(os.readlink(src), dst)
        copied = os.lstat(dst)
    else:
        if not stat.S_ISREG(before.st_mode):
            raise OSError(errno.EINVAL, "not a regular review file")
        if copy_only and before.st_size > READ_LIMIT:
            raise ValueError("the review file is too large")
        if server and before.st_size > READ_LIMIT:
            raise OSError(errno.EFBIG, "the review file is too large")

        # A private folder lets a failed copy be removed without ever
        # unlinking the review name. Even its child fits wherever dst fits.
        length = min(12, len(dst.name) - 2)
        folder = None
        if length > 0:
            for _ in range(100):
                candidate = dst.parent / os.urandom(6).hex()[:length]
                try:
                    candidate.mkdir(mode=0o700)
                except FileExistsError:
                    continue
                except OSError:
                    # Some shares allow creating files but not folders, and
                    # say so with one error or another.
                    break
                folder = candidate
                break
        with ExitStack() as cleanup:
            if folder is not None:
                part = folder / "f"
                cleanup.callback(_remove_review_folder, folder)
                copied = _write_review_copy(src, part, before, keep_metadata, cleanup,
                                            sync=not copy_only)
            else:
                # Some shares allow files but not subfolders. Finish the
                # copy under a short exclusive name beside the review name.
                for _ in range(100):
                    part = dst.with_name(os.urandom(6).hex()[:len(dst.name)])
                    if part.name == dst.name.casefold():
                        continue
                    try:
                        copied = _write_review_copy(src, part, before, keep_metadata, cleanup,
                                                    sync=not copy_only)
                        break
                    except FileExistsError:
                        continue
                else:
                    raise OSError(errno.EBUSY, "no free temporary name for the review copy")
            # Copying file metadata can change the staged file's mtime.
            staged = part.lstat()
            if not os.path.samestat(copied, staged) or copied.st_size != staged.st_size:
                raise OSError(errno.EIO, "the staged review copy changed")
            write_through = os.name == "nt" and not copy_only
            try:
                published = _move_exclusive(part, dst, staged=True, write_through=write_through)
            except OSError:
                try:
                    there = _review_stat(dst)
                except OSError:
                    raise ReviewMoveStopped(_UNCERTAIN_REVIEW_MOVE) from None
                if not _same_review_file(staged, there):
                    raise
                published = True
        if not published:
            if copy_only:
                raise OSError(errno.ENOTSUP, "cannot publish the review copy exclusively")
            raise ReviewMoveStopped(_NO_SAFE_REVIEW_MOVE)
        copied = staged
    if not copy_only:
        if os.name == "posix":
            try:
                _sync_review_folder(dst.parent)
            except OSError:
                raise ReviewMoveStopped(_UNCERTAIN_REVIEW_MOVE) from None
        _finish_review_move(src, dst, before, copied)
    else:
        if not _same_review_file(copied, _review_stat(dst)):
            raise OSError(errno.EIO, "the review copy changed")
        if not _same_review_file(before, os.stat(src) if follow_source else _review_stat(src)):
            raise ReviewSourceChanged(dst)


def _sync_review_folder(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _remove_review_folder(folder):
    try:
        folder.rmdir()
    except OSError:
        # A leftover copy is reported by _remove_review_part. The folder's
        # refusal must not hide that message.
        pass


def _remove_review_part(part, created):
    try:
        there = part.lstat()
        if os.path.samestat(created, there):
            if os.name == "nt" and not there.st_mode & stat.S_IWRITE:
                part.chmod(stat.S_IWRITE)
            part.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        raise ReviewMoveStopped(
            "The drive could not remove a temporary copy in Manual Review. "
            "Check that folder before trying again.") from None


def _write_review_copy(src, dst, before, keep_metadata, cleanup, *, sync):
    with open_to_read(src, "rb") as source:
        opened = os.fstat(source.fileno())
        if (not os.path.samestat(before, opened) or before.st_size != opened.st_size
                or before.st_mtime_ns != opened.st_mtime_ns):
            raise ReviewSourceChanged()
        # The server and copy_only create data files. Never turn a
        # shared file into an executable owned by the account doing the copy.
        mode = stat.S_IMODE(before.st_mode)
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                     mode if keep_metadata else mode & 0o666)
        with os.fdopen(fd, "wb") as out:
            cleanup.callback(_remove_review_part, dst, os.fstat(fd))
            remaining = before.st_size
            while remaining:
                chunk = source.read(min(remaining, 1 << 20))
                if not chunk:
                    raise OSError(errno.EIO, "incomplete review copy")
                out.write(chunk)
                remaining -= len(chunk)
            out.flush()
            copied = os.fstat(fd)
            if (source.read(1) or copied.st_size != before.st_size
                    or os.fstat(source.fileno()).st_mtime_ns != before.st_mtime_ns):
                raise OSError(errno.EIO, "incomplete review copy")
            # copystat needs paths for file flags on macOS. The destination
            # here is still the staged file.
            if keep_metadata:
                shutil.copystat(src, dst)
            if sync:
                os.fsync(fd)
            return copied


# Names at which this process found somebody else's file when it came to put
# a document there, and what it placed itself. An app cleans up after a
# failed save by deleting or writing over the document's name, and neither
# may touch a file that is not the run's (#362). Both are of this process
# alone, since the next run asks for a free name again.
_taken: set = set()
_placed: dict = {}


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _digest(path):
    """What a plain file at path holds, as a hash, or None when it cannot
    be read."""
    try:
        if stat.S_ISREG(os.lstat(path).st_mode):
            return hashlib.sha256(read_plain(path)).digest()
    except (OSError, ValueError):
        pass
    return None


def _still_ours(mine, path) -> bool:
    """Whether the file at path is the one _note_placed noted as mine,
    unchanged since. It is when it holds the very bytes this process put
    there. Its number cannot say so on every drive, since some network and
    virtual drives number no files, and FAT and exFAT can give a file
    another number when it is renamed. A copy of the same bytes from
    somebody else counts as ours too, and nothing is lost with it. When the
    bytes cannot be read, the number, size and time decide, and a file with
    no number is then not taken for ours."""
    if mine is None:
        return False
    placed, digest = mine
    try:
        there = os.lstat(path)
    except OSError:
        return False
    if there.st_size != placed.st_size:
        return False
    held = _digest(path)
    if digest is not None and held is not None:
        return held == digest
    return bool(placed.st_ino) and _same_review_file(placed, there)


def _is_ours(path) -> bool:
    """Whether the file at path is the one this process placed there."""
    return _still_ours(_placed.get(_key(path)), path)


def _note_taken(path) -> None:
    if os.path.lexists(path) and not _is_ours(path):
        _taken.add(_key(path))


def _note_placed(path, digest) -> None:
    _taken.discard(_key(path))
    try:
        _placed[_key(path)] = os.lstat(path), digest
    except OSError:
        _placed.pop(_key(path), None)


def name_taken(path) -> bool:
    """Whether a save of this process was refused the name path, since a
    file it did not put there has it, and that file is there still."""
    key = _key(path)
    if key not in _taken:
        return False
    if os.path.lexists(path):
        return True
    _taken.discard(key)
    return False


def _name_is_taken():
    # Without the name, which can hold an account and can reach a record.
    return FileExistsError(errno.EEXIST, "a file that came meanwhile has the document's name")


def remove_unkept(path, missing_ok: bool = False) -> None:
    """Path(path).unlink(missing_ok), for a document a run does not keep.
    Nothing when the name was refused to this run (name_taken), since the
    file there is somebody else's."""
    if not name_taken(path):
        Path(path).unlink(missing_ok=missing_ok)


def place_new(staged, path) -> None:
    """The one way the core puts a new document at its name, a staged file
    beside it moved there and never over a file that has the name (move_new).
    FileExistsError when one does, any other OSError when it cannot be
    moved, and the staged file is then the caller's still."""
    digest = _digest(staged)
    try:
        move_new(staged, path)
    except FileExistsError:
        _note_taken(path)
        raise _name_is_taken() from None
    except OSError:
        _note_taken(path)
        raise
    _note_placed(path, digest)


def staging_name(path) -> Path:
    """A short name nobody can guess beside path. It does not grow with the
    document's, so a path that fits Windows' 259 characters as the document
    still fits as this, and it ends as an unfinished download does."""
    return Path(path).with_name(".%s.part" % os.urandom(4).hex())


@contextmanager
def _staged(path, data):
    """data, bytes or an open file, in a new file of its own beside path,
    taken away afterwards when it was not moved. It is opened so it can
    never be anything already there (O_EXCL), and made in that folder as any
    file is, so it takes the folder's permissions. A save that fails leaves
    nothing at path, so a file there is noted as somebody else's."""
    path = Path(path)
    if on_server():
        hold(path.parent)
    # Made when it is not there yet, as Playwright's save_as made it.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = staging_name(path)
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_BINARY", 0), 0o666)
        try:
            with os.fdopen(fd, "wb") as out:
                if isinstance(data, bytes):
                    out.write(data)
                else:
                    shutil.copyfileobj(data, out, 1 << 20)
            yield tmp
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    except BaseException:
        _note_taken(path)
        raise


def copy_new(src, path) -> None:
    """The file at src copied to the new name path whole, on both editions,
    and never over a file that has it (place_new). src is the browser's own
    copy or one in a private temporary folder, never a file of the share.
    OSError when it cannot be copied, FileExistsError when the name was
    taken, and on the server LeadsOut when path's folder leads out of the
    data folder."""
    with open(src, "rb") as f, _staged(path, f) as tmp:
        place_new(tmp, path)


def write_new(path, data: bytes) -> None:
    """A document's bytes written to the new name path whole, and never over
    a file that has it (place_new). It raises as copy_new does."""
    with _staged(path, data) as tmp:
        place_new(tmp, path)


def write_print(path, data: bytes) -> None:
    """write_new, for a page printed to PDF. A receipt that fails its check
    is printed once more under the same name, so a file there gives way when
    it is the one this process placed, unchanged since (_still_ours). It is
    moved aside first and looked at again there, so a file that came in the
    instant between is put back, and never replaced."""
    path = Path(path)
    if not _is_ours(path):
        write_new(path, data)
        return
    mine = _placed[_key(path)]
    with _staged(path, data) as tmp:
        aside = staging_name(path)
        move_new(path, aside)
        try:
            if not _still_ours(mine, aside):
                raise _name_is_taken()
            place_new(tmp, path)
        except BaseException:
            try:
                move_new(aside, path)
            except OSError as e:
                # Its name was taken in that instant too. It stays under the
                # name it has, since nothing here may be lost.
                log.warning("a file moved aside for a new print could not be put back: %s",
                            type(e).__name__)
            _note_taken(path)
            raise
        try:
            os.unlink(aside)
        except OSError as e:
            log.info("could not remove the print a new one replaced: %s", type(e).__name__)


def move_in(src, path) -> None:
    """A file the browser saved, moved to the new name path and never over a
    file that has it (place_new). Across drives it is copied whole first.
    On the server src has to be a plain file of its own, as for move. OSError
    when it cannot be moved, and src is then where it was."""
    path = Path(path)
    if on_server():
        hold(path.parent)
    before = os.lstat(src)
    if on_server() and (_is_link(src, before) or not stat.S_ISREG(before.st_mode)
                        or before.st_nlink > 1):
        raise OSError(errno.EINVAL, "not a plain file of its own")
    try:
        place_new(src, path)
        return
    except OSError as e:
        if e.errno != errno.EXDEV and getattr(e, "winerror", None) != _NOT_SAME_DEVICE:
            raise
    with open_to_read(src, "rb") as f, _staged(path, f) as tmp:
        place_new(tmp, path)
    try:
        if _same_review_file(before, os.lstat(src)):
            os.unlink(src)
    except OSError as e:
        # The document is in its place, so this is no failed save.
        log.info("could not remove the browser's copy: %s", type(e).__name__)


def write_bytes(path, data: bytes) -> None:
    """Path(path).write_bytes(data), through open_to_write on the server.
    FileExistsError at a name refused to this run (name_taken), so an app
    that tries another way after a refused save never writes over the file
    that has the name."""
    if name_taken(path):
        raise _name_is_taken()
    if not on_server():
        Path(path).write_bytes(data)
    else:
        with open_to_write(path, "wb") as f:
            f.write(data)
    _note_placed(path, hashlib.sha256(data).digest())


# Folders below a run's own that nothing a run does writes into, so a link
# in one leads nowhere a run goes. A virtual environment holds links to the
# system's Python, and a browser profile copied from a desktop holds links
# of its own.
_NOWHERE_A_RUN_WRITES = (".venv", "venv", "__pycache__")


def _walked(name: str) -> bool:
    if name in _NOWHERE_A_RUN_WRITES:
        return False
    # A profile folder, and the one beside it for a fallback browser or a
    # brand named in the "browser" setting (browser.PROFILE_ENDS, #222).
    from .browser import PROFILE_ENDS
    return not any(name.endswith("browser-profile" + end) for end in ("",) + PROFILE_ENDS)


def _download_folder(name: str) -> bool:
    return name.startswith(".") and name.endswith("-downloads")


def first_link_out(root, folders=None) -> str | None:
    """The first file or folder a run could write through that is a link
    leading outside the data folder, or None.

    Every entry of root itself is looked at. Below it the folders a run
    writes into are walked, those named in `folders` and a browser's
    .<name>-downloads, or every folder when `folders` is None, all but a
    virtual environment, a cache and a browser profile, which no run writes
    into. A folder that is a link staying inside the data folder is walked
    where it leads, since a run writes there through it, each place once."""
    data = data_folder()
    top = os.path.realpath(root)
    stack, seen = [], set()

    def look(folder: str, at_top: bool):
        try:
            with os.scandir(folder) as entries:
                found = list(entries)
        except OSError:
            return None
        for entry in found:
            if entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction()):
                where = os.path.realpath(entry.path)
                if not _within(where, data):
                    return entry.path
                walk = os.path.isdir(where)
            else:
                where = entry.path
                try:
                    walk = entry.is_dir(follow_symlinks=False)
                except OSError:
                    walk = False
            if not walk or not _walked(entry.name):
                continue
            if at_top and folders is not None and entry.name not in folders \
                    and not _download_folder(entry.name):
                continue
            stack.append(where)
        return None

    seen.add(os.path.normcase(top))
    found = look(top, True)
    while found is None and stack:
        folder = stack.pop()
        key = os.path.normcase(os.path.realpath(folder))
        if key in seen:
            continue
        seen.add(key)
        found = look(folder, False)
    return found
