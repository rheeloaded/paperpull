"""No app writes a file the plain way, and the core only where reviewed.
Each goes through the core's shared_folder, which writes as the plain call
does on the desktop and never through a link on PaperPull Server.

On the server every provider's folder is in the data folder, often a share
other people on the network can write to and leave a link in. A download's
name is one anybody can guess, the date and the provider, and so is the
staged name it is written to first. A plain write_bytes there wrote the
document through a link left at the name, wherever it led, the server's own
password file among the places (a private report of 2026-11-10). There
were 97 of them, in 64 apps.

Playwright writes a file the same plain way when it is handed a path, a
download's save_as, a page's pdf(path=) and screenshot(path=), the last at
fixed names such as Diagnostics/diagnose-documents.png in 28 apps. So do
shutil's copies and its move, which also moves a file into the folder a
link at its name leads to. Each goes through shared_folder too, and in the
core, where the helpers themselves live, each plain write left is one
reviewed here with what it touches.
"""
import ast
import os
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
# Never into a virtual environment a checkout keeps beside an app's code,
# nor a copy a build or an install made (test_no_census_reads_a_copy_a_build_made).
SKIP = {"tests", ".venv", "venv", "__pycache__", "node_modules", "build", "dist",
        "site-packages"}
APPROVED = ("shared_folder.", "_shared_folder.")

# The core's plain writes, by file, function and call, each as many times
# as it is there. Reviewed 2026-11-14.
CORE_REVIEWED = {
    "shared_folder.py:open_to_write:open('?')": "the desktop branch",
    "shared_folder.py:write_whole:os.open(write)": "a new file of its own, O_EXCL and O_NOFOLLOW",
    "shared_folder.py:_link_new:os.link": "a second name for delivery or Manual Review, never over a taken name",
    "shared_folder.py:_write_review_copy:os.open(write)": "creates a new file exclusively",
    "shared_folder.py:_write_review_copy:shutil.copystat": "open handles on POSIX, the exclusively opened output on Windows",
    "shared_folder.py:_copy_review_file:os.symlink": "carries a desktop link itself to a free name",
    "shared_folder.py:copy_whole:os.open(write)": "a new file of its own, O_EXCL and O_NOFOLLOW",
    "pdf_reader.py:_trim:os.open(write)": "a new file of its own, O_EXCL and O_NOFOLLOW",
    "pdf_reader.py:_serve:os.open(write)": "os.devnull",
    "shared_folder.py:_open_plain:os.open(?)": "the link-safe open itself, O_NOFOLLOW and fstat",
    "shared_folder.py:read_plain:os.open(?)": "the link-safe reader itself, O_RDONLY",
    "intake.py:_opener:os.open(?)": "the opener of plain_sha256's open(path, 'rb'), whose "
                                    "flags are open()'s for a read, O_NONBLOCK added",
    "shared_folder.py:copy_whole:shutil.copyfileobj": "into its own new file, O_EXCL and O_NOFOLLOW",
    "shared_folder.py:open_to_read:open('?')": "the desktop branch, read or rb only",
    "browser.py:_remember_declined:marker.write_text": "Playwright's browsers folder, never the share",
    "intake.py:save_download_as:download.save_as": "into a private folder in the system's "
                                                   "temporary folder, never the share",
    "pdf_reader.py:_serve:open('w')": "os.devnull",
    "renaming.py:_moved_across:shutil.copyfileobj": "into a file open_to_write opened",
    "shared_folder.py:move:shutil.move": "the desktop branch",
    "shared_folder.py:write_bytes:Path(path).write_bytes": "the desktop branch",
    "storage.py:backup_file:shutil.copy2": "the desktop branch",
    "storage.py:backup_file:shutil.copyfileobj": "into a file open_to_write opened",
    "storage.py:backup_file:shutil.copystat": "onto the file open_to_write just wrote",
    "storage.py:ensure:probe.write_text": "the desktop branch, the server's probe is mkstemp",
    "storage.py:ensure_owner:Path(config_path).write_text": "the desktop branch",
    "testkit.py:receipt_app:cfg.write_text": "test support, a temp folder",
    "testkit.py:file_a_receipt:out.write_bytes": "test support, a temp folder",
    "testkit.py:fake:out.write_bytes": "test support, a temp folder",
}


# A reviewed write that is there more than once, and how many times.
CORE_COUNTS = {"shared_folder.py:_write_review_copy:shutil.copystat": 2}


def _sources(top_folder: Path):
    for top, dirs, files in os.walk(top_folder):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.endswith("browser-profile"))
        for name in sorted(files):
            if name.endswith(".py"):
                yield Path(top) / name


def _mode(call):
    """The mode an open is asked for, the second argument of open() and the
    first of a path's own open()."""
    at = 0 if isinstance(call.func, ast.Attribute) and ast.unparse(call.func) != "io.open" else 1
    if len(call.args) > at:
        given = call.args[at]
    else:
        given = next((kw.value for kw in call.keywords if kw.arg == "mode"), None)
    if given is None:
        return "r"
    # A mode that is not written out could be any, so it is counted.
    return str(given.value) if isinstance(given, ast.Constant) else "?"


WRITE_FLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_APPEND", "O_TRUNC")
READ_FLAGS = {"os", "getattr", "O_RDONLY", "O_BINARY", "O_NOFOLLOW", "O_NONBLOCK", "O_CLOEXEC",
              "O_NOCTTY", "O_NOINHERIT"}


def _writes_by_flags(call) -> str:
    """"write" for an os.open whose flags ask to write, "?" for one whose
    flags are not written out where it is called, and "" for a read."""
    flags = call.args[1] if call.args[1:] else next(
        (kw.value for kw in call.keywords if kw.arg == "flags"), None)
    if flags is None:
        return "?"
    text = ast.unparse(flags)
    if any(f in text for f in WRITE_FLAGS):
        return "write"
    # A read only when every flag in it is one that only reads, so a
    # variable mixed in, O_RDONLY | w, is counted.
    names = {n.attr if isinstance(n, ast.Attribute) else n.id for n in ast.walk(flags)
             if isinstance(n, (ast.Attribute, ast.Name))}
    names |= {n.value for n in ast.walk(flags)
              if isinstance(n, ast.Constant) and isinstance(n.value, str)}
    return "" if names and names <= READ_FLAGS else "?"


def _plain_writes(path: Path) -> list:
    """(line, function, call) for each plain write in a file."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}

    def function_of(node):
        while node in parents:
            node = parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node.name
        return "<module>"

    out = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        name = ast.unparse(n.func)
        if name.startswith(APPROVED):
            continue
        what = None
        if isinstance(n.func, ast.Attribute) and n.func.attr in ("write_bytes", "write_text",
                                                                 "save_as"):
            what = name
        elif (isinstance(n.func, ast.Attribute) and n.func.attr in ("pdf", "screenshot")
              and any(k.arg == "path" for k in n.keywords)):
            what = "%s(path=)" % name
        elif name.startswith("shutil.copy") or name in ("shutil.move", "os.link", "os.symlink"):
            what = name
        elif name == "os.open" and _writes_by_flags(n):
            what = "os.open(%s)" % _writes_by_flags(n)
        elif name in ("open", "io.open") and any(c in _mode(n) for c in "wax+?"):
            what = "%s(%r)" % (name, _mode(n))
        elif (isinstance(n.func, ast.Attribute) and n.func.attr == "open" and name != "os.open"
              and any(c in _mode(n) for c in "wax+")):
            # A path's own open, whose mode is written out. Another
            # object's open, a URL opener's or a ZIP member's, takes no mode.
            what = "%s(%r)" % (name, _mode(n))
        if what:
            out.append((n.lineno, function_of(n), what))
    return out


def test_every_app_writes_through_the_core():
    plain = ["%s:%d %s" % (p.relative_to(REPO / "apps").as_posix(), line, what)
             for p in _sources(REPO / "apps") for line, _fn, what in _plain_writes(p)]
    assert not plain, plain


def test_nothing_reaches_shutil_os_or_open_by_another_name():
    """So the census is never passed by `from shutil import move`, in an
    app or in the core."""
    found = []
    for p in list(_sources(REPO / "apps")) + sorted((REPO / "core" / "paperpull_core").glob("*.py")):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8-sig"))):
            if isinstance(n, ast.ImportFrom) and n.module in ("shutil", "io", "os") and \
                    any(a.name in ("move", "copy", "copy2", "copyfile", "copyfileobj",
                                   "copytree", "copystat", "copymode", "open", "link",
                                   "symlink", "replace", "rename")
                        for a in n.names):
                found.append("%s:%d from %s import" % (p.name, n.lineno, n.module))
            if isinstance(n, ast.Import) and any(a.name in ("shutil", "os") and a.asname
                                                 for a in n.names):
                found.append("%s:%d import as" % (p.name, n.lineno))
    assert not found, found


def _core_writes() -> Counter:
    core = REPO / "core" / "paperpull_core"
    return Counter("%s:%s:%s" % (p.name, fn, what) for p in sorted(core.glob("*.py"))
                   for _line, fn, what in _plain_writes(p))


def test_every_plain_write_left_in_the_core_is_one_reviewed():
    """Counted, so a second write added beside a reviewed one is seen."""
    found = _core_writes()
    unreviewed = sorted(k for k in found if k not in CORE_REVIEWED)
    assert not unreviewed, "write these through shared_folder, or review them: %s" % unreviewed
    more = {k: n for k, n in found.items() if n > CORE_COUNTS.get(k, 1)}
    assert not more, "more of these than were reviewed: %s" % more


def test_every_core_write_reviewed_is_still_there():
    gone = sorted(set(CORE_REVIEWED) - set(_core_writes()))
    assert not gone, gone


def test_there_are_apps_to_look_at():
    assert sum(1 for _ in _sources(REPO / "apps")) > 200
