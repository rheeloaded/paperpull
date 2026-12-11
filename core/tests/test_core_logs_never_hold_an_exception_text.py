"""A log that can be shared never holds an exception's own text (#core-log).

An OSError's text names the whole path, which holds the user's home folder and
account folders; other exceptions carry page text or an address. So a log line
in the core names the exception's type (or error_kind) and never the exception.

The census reads the source: inside an `except ... as e` it finds each log
call that is handed `e` bare, `str(e)`, `repr(e)`, `exc_info=` or is
`log.exception`. No allowlist is needed.
"""
import ast
import logging
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parent.parent / "paperpull_core"
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "critical", "exception", "log"}
LOG_NAMES = {"log", "logger", "logging", "_log", "LOG"}


def _is_log_call(node):
    f = node.func
    return (isinstance(f, ast.Attribute) and f.attr in LOG_METHODS
            and isinstance(f.value, ast.Name) and f.value.id in LOG_NAMES)


def _holds_bare(arg, name):
    """True when the argument is the exception, or its str()/repr()/format."""
    for n in ast.walk(arg):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("str", "repr", "format"):
            if any(isinstance(a, ast.Name) and a.id == name for a in n.args):
                return True
    if isinstance(arg, ast.Name) and arg.id == name:
        return True
    if isinstance(arg, (ast.Tuple, ast.List)):
        return any(_holds_bare(e, name) for e in arg.elts)
    if isinstance(arg, ast.BinOp):
        return _holds_bare(arg.left, name) or _holds_bare(arg.right, name)
    return False


def offenders():
    found = []
    for path in sorted(CORE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for h in ast.walk(tree):
            if not isinstance(h, ast.ExceptHandler):
                continue
            for call in (n for s in h.body for n in ast.walk(s)):
                if not (isinstance(call, ast.Call) and _is_log_call(call)):
                    continue
                bad = (call.func.attr == "exception"
                       or any(k.arg == "exc_info" for k in call.keywords)
                       or (h.name and any(_holds_bare(a, h.name) for a in call.args)))
                if bad:
                    found.append("%s:%d" % (path.name, call.lineno))
    return found


def test_no_core_log_call_is_handed_an_exception():
    assert offenders() == []


def test_the_census_sees_a_bare_exception():
    tree = ast.parse("try:\n    pass\nexcept OSError as e:\n    log.info('x %s', e)\n")
    h = next(n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler))
    call = next(n for n in ast.walk(h) if isinstance(n, ast.Call))
    assert _is_log_call(call) and _holds_bare(call.args[1], "e")


PATH = "/home/alex/Statements/Chase 1234.pdf"


def test_a_listing_note_that_cannot_be_written_keeps_the_path_out_of_the_log(caplog, monkeypatch):
    from types import SimpleNamespace
    from paperpull_core import listing

    def boom(*a, **k):
        raise OSError(13, "Permission denied", PATH)
    monkeypatch.setattr(listing, "atomic_write_json", boom)
    app = SimpleNamespace(paths=SimpleNamespace(last_listing=Path(PATH)))
    with caplog.at_level(logging.DEBUG):
        assert listing._write(app, {}) is False
    assert "could not note how the list was read" in caplog.text
    assert "PermissionError" in caplog.text
    assert "/home/alex" not in caplog.text and "Statements" not in caplog.text
