"""A log that can be shared never holds an exception's own text (#core-log).

An OSError's text names the whole path, which holds the user's home folder and
account folders. Other exceptions carry page text or an address. So a log line
names the exception's type (or error_kind) and never the exception.

The census reads the core and the apps for log and print calls that use
exception text. The apps still being fixed are listed below (#308).
"""
import ast
import logging
from collections import defaultdict
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parent.parent / "paperpull_core"
APPS = Path(__file__).resolve().parents[2] / "apps"
LOG_METHODS = {"debug", "info", "warning", "warn", "error", "critical", "exception", "log"}
LOG_NAMES = {"log", "logger", "logging", "_log", "LOG"}


# This list may only shrink. Drop an app as soon as the census is clear.
APPS_STILL_LOGGING_EXCEPTIONS = {
    "aliexpress",
    "ing",
    "marcus",
    "marinwater",
    "mercury",
    "nelnet",
    "nwnatural",
    "optum",
    "paypal",
    "poppins",
    "portlandgeneral",
    "raisin",
    "renaultbank",
    "republicservices",
    "schwab",
    "sdge",
    "shelbycounty",
    "simmons",
    "simplisafe",
    "sonic",
    "sparkassepc",
    "spectrum",
    "starlink",
    "strike",
    "stripe",
    "treasurydirect",
    "tualatin",
    "ubiquiti",
    "united",
    "ups",
    "venmo",
    "verizonmobile",
    "ziply",
}


def _is_log_call(node):
    f = node.func
    return (isinstance(f, ast.Attribute) and f.attr in LOG_METHODS
            and isinstance(f.value, ast.Name) and f.value.id in LOG_NAMES)


def _holds_bare(arg, name):
    """True when the argument holds the exception itself or its text, in any
    form: bare, str()/repr()/format(), an f-string, % or .format(), a join by +."""
    for n in ast.walk(arg):
        if isinstance(n, (ast.Name, ast.Attribute, ast.Subscript)) and ast.unparse(n) == name:
            # The only safe uses are type(e), error_kind(e) and list_code(e), and e.errno.
            if not _safe_use(arg, n):
                return True
    return False


def _safe_use(root, target):
    for n in ast.walk(root):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) \
                and n.func.id in ("type", "error_kind", "waited_on") and target in n.args:
            return True
        # The core's error_kind reached through its module, failure.error_kind(e),
        # and list_code, which gives a list stop's fixed words the same way.
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                and n.func.attr in ("error_kind", "list_code") and isinstance(n.func.value, ast.Name) \
                and n.func.value.id == "failure" and target in n.args:
            return True
        if isinstance(n, ast.Attribute) and n.value is target and n.attr == "errno":
            return True
    return False


PATH_WORDS = {"url", "href", "path", "dirpath", "folder", "zip_path", "src", "dest", "dst", "target"}


ADDRESS_ATTRS = ("url", "href", "path", "src", "dest")


def _holds_a_name(arg, built=frozenset()):
    """True when a log argument may print a file, folder or address, or a
    variable the same function built from one (`msg = str(path)`)."""
    for n in ast.walk(arg):
        if isinstance(n, ast.Name) and n.id in built:
            return True
        if isinstance(n, ast.Attribute) and n.attr in ADDRESS_ATTRS:
            return True
        # .name, .stem, .parent and .suffix on any receiver, Path(value).name too.
        if isinstance(n, ast.Attribute) and n.attr in ("name", "stem", "parent", "suffix"):
            return True
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("Path", "str", "repr") \
                and any(isinstance(a, ast.Name) and a.id in PATH_WORDS for a in n.args):
            return True
        if isinstance(n, ast.Name) and n.id in PATH_WORDS:
            return True
    return False


def _is_print(node):
    return isinstance(node.func, ast.Name) and node.func.id == "print"


def _log_calls(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and _is_log_call(n):
            yield n


# What a run prints goes to the panel and counts as output, so print() is held
# to the same two rules as a log call. These few name a file the person has to
# close or a config they have to change, which is the point of the line: the
# ledger file (index, order or waiting csv), never a statement or a receipt.
PRINTS_THAT_NAME_A_FILE = {
    ("ports.py", "say_at_sign_in"),        # which other configs share a port, to change
    ("renaming.py", "review_names"),       # which ledger files are held open
    ("renaming.py", "_say_review_undone"), # each receipt's current and old name, which the person renames back by hand
    ("storage.py", "atomic_write_text"),   # the ledger file open in Excel
    ("storage.py", "_open_to_append"),     # the ledger file open in Excel
    ("storage.py", "save"),                # the progress file held open, by its own name only (never its folder)
    ("storage.py", "_said_kept"),          # the ledger file and its waiting file
}


def _print_names_offenders():
    found = []
    for path in sorted(CORE.rglob("*.py")):
        for f, c, built in _calls_with_what_was_built(ast.parse(path.read_text(encoding="utf-8"))):
            if (_is_print(c) and (path.name, getattr(f, "name", "")) not in PRINTS_THAT_NAME_A_FILE
                    and _call_names_a_name(c, built)):
                found.append("%s:%d" % (path.name, c.lineno))
    return sorted(set(found))


def _args_of(call):
    return list(call.args) + [k.value for k in call.keywords if k.arg != "exc_info"]


def offenders(source_of=None):
    found = []
    for path in sorted(CORE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        found += ["%s:%d" % (path.name, c.lineno) for c in _census(tree)]
    return found


def _in_scope(node):
    yield node
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            yield from _in_scope(child)


def _census(tree):
    out = []
    for scope in ast.walk(tree):
        if isinstance(scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.extend(_scope_offenders(scope))
    return out


def _target_names(target):
    if isinstance(target, (ast.Tuple, ast.List)):
        for item in target.elts:
            yield from _target_names(item)
    elif isinstance(target, ast.Starred):
        yield from _target_names(target.value)
    elif isinstance(target, (ast.Name, ast.Attribute, ast.Subscript)):
        yield ast.unparse(target)


def _bindings(node):
    if isinstance(node, ast.Assign):
        for target in node.targets:
            yield target, node.value
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
        yield node.target, node.value
    elif isinstance(node, (ast.For, ast.AsyncFor)):
        yield node.target, node.iter
    elif isinstance(node, ast.withitem) and node.optional_vars is not None:
        yield node.optional_vars, node.context_expr
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
            and node.func.attr in {"append", "extend", "insert", "add", "update", "setdefault"}:
        for arg in [*node.args, *(kw.value for kw in node.keywords)]:
            yield node.func.value, arg


def _scope_offenders(scope, handler_name=None):
    nodes = list(_in_scope(scope))
    built = set()
    offenders = set()
    assignments = [(node, value, tuple(_target_names(target)))
                   for node in nodes for target, value in _bindings(node)]
    if handler_name:
        for stmt, value, targets in assignments:
            if _holds_bare(value, handler_name):
                built.update(targets)
    calls = [n for n in nodes if isinstance(n, ast.Call) and (_is_log_call(n) or _is_print(n))]
    for handler in (n for n in nodes if not handler_name and isinstance(n, ast.ExceptHandler)):
        body = {n for stmt in handler.body for n in ast.walk(stmt)}
        if handler.name:
            for nested in body:
                if isinstance(nested, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                    offenders.update(_scope_offenders(nested, handler.name))
        for stmt, value, targets in assignments:
            if stmt in body and handler.name and _holds_bare(value, handler.name):
                built.update(targets)
        for call in body:
            if not isinstance(call, ast.Call) or not (_is_log_call(call) or _is_print(call)):
                continue
            if (getattr(call.func, "attr", "") == "exception"
                                 or any(k.arg == "exc_info" for k in call.keywords)
                                 or (handler.name and any(_holds_bare(a, handler.name) for a in _args_of(call)))):
                offenders.add(call)
    # A name can be set in another branch or a previous loop iteration.
    while built:
        before = len(built)
        for stmt, value, targets in assignments:
            if any(_holds_bare(value, name) for name in built):
                built.update(targets)
        if len(built) == before:
            break
    offenders.update(call for call in calls if
                     any(_holds_bare(a, name) for a in _args_of(call) for name in built))
    return sorted(offenders, key=lambda call: (call.lineno, call.col_offset))


def _call_names_a_name(c, built=frozenset()):
    """Every argument counts, the format string too: 'saved %s' % path and
    'saved {}'.format(path) are the first argument."""
    args = c.args if _is_print(c) else _args_of(c)
    return any(_holds_a_name(a, built) for a in args)


def _built_from_a_name(func):
    """Variables a function assigns from a file, folder or address."""
    def text_of(v):
        return (isinstance(v, (ast.JoinedStr, ast.BinOp))
                or (isinstance(v, ast.Call) and (getattr(v.func, "id", "") in ("str", "repr", "Path")
                                                 or getattr(v.func, "attr", "") in ("as_posix", "format", "joinpath"))))
    return frozenset(t.id for st in ast.walk(func) if isinstance(st, ast.Assign)
                     and text_of(st.value) and _holds_a_name(st.value)
                     for t in st.targets if isinstance(t, ast.Name))


def _calls_with_what_was_built(tree):
    """Each log or print call with the names its own function built, and a
    function's own calls only once."""
    seen = set()
    for f in ast.walk(tree):
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
            built = _built_from_a_name(f)
            for c in ast.walk(f):
                if isinstance(c, ast.Call) and (_is_log_call(c) or _is_print(c)) and id(c) not in seen:
                    seen.add(id(c))
                    yield f, c, built
    for c in ast.walk(tree):
        if isinstance(c, ast.Call) and (_is_log_call(c) or _is_print(c)) and id(c) not in seen:
            yield None, c, frozenset()


def names_offenders():
    found = []
    for path in sorted(CORE.rglob("*.py")):
        for f, c, built in _calls_with_what_was_built(ast.parse(path.read_text(encoding="utf-8"))):
            if _is_log_call(c) and _call_names_a_name(c, built):
                found.append("%s:%d" % (path.name, c.lineno))
    return found


def test_no_core_log_call_is_handed_an_exception():
    assert offenders() == []


@pytest.fixture(scope="module")
def app_offenders():
    found = defaultdict(set)
    # Read only the app's own modules. Tests and their stand-ins live below tests/.
    for path in sorted(APPS.glob("*/*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for call in _census(tree):
            found[path.parent.name].add(f"{path.relative_to(APPS)}:{call.lineno}")
    return found


def test_apps_outside_the_list_keep_exception_text_out(app_offenders):
    unexpected = app_offenders.keys() - APPS_STILL_LOGGING_EXCEPTIONS
    lines = sorted(line for app in unexpected for line in app_offenders[app])
    assert not lines, "Use the exception kind on these lines:\n" + "\n".join(lines)


def test_every_app_on_the_list_still_has_an_offending_line(app_offenders):
    stale = sorted(APPS_STILL_LOGGING_EXCEPTIONS - app_offenders.keys())
    assert not stale, "Drop these apps from the list: " + ", ".join(stale)


# What an app names a stop or an error it hands to a function of its own, such
# as list_changed(self, stop), where no except clause shows what it is.
HANDED_ON = {"stop", "e", "exc", "err", "error"}


def _logs_of_a_stop_handed_on(tree):
    """Log calls that hold the text of a stop or an error the function took."""
    for f in ast.walk(tree):
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
            took = {a.arg for a in [*f.args.posonlyargs, *f.args.args, *f.args.kwonlyargs]} & HANDED_ON
            for c in _in_scope(f):
                if isinstance(c, ast.Call) and _is_log_call(c) and any(
                        _holds_bare(a, name) for a in _args_of(c) for name in took):
                    yield c


def test_no_cleared_app_logs_the_text_of_a_stop_it_was_handed():
    lines = [f"{path.relative_to(APPS)}:{call.lineno}" for path in sorted(APPS.glob("*/*.py"))
             if path.parent.name not in APPS_STILL_LOGGING_EXCEPTIONS
             for call in _logs_of_a_stop_handed_on(ast.parse(path.read_text(encoding="utf-8")))]
    assert not lines, "Use the exception kind on these lines:\n" + "\n".join(lines)


@pytest.mark.parametrize("value, caught", [("stop", True), ("str(stop)", True),
                                           ("type(stop).__name__", False)])
def test_a_stop_handed_on_is_seen_in_a_log_call(value, caught):
    tree = ast.parse("def list_changed(self, stop):\n    log.info('again: %%s', %s)\n" % value)
    assert bool(list(_logs_of_a_stop_handed_on(tree))) is caught


# The apps whose list stops carry the check that stopped them as `code`
# (failure.list_code), and what a code may be built from besides words written
# at the raise: a name each app hands on, which holds its own fixed words.
CODED = ("alpaca", "amazonvisa", "bbva", "bilt", "bwbank", "cetera", "chasebusiness", "coinbase",
         "direkt1822", "dkb", "firsthorizon", "hanseatic", "irs", "kaiser")
CODED_STOPS = {"ListStopped", "CardListUnread", "NoReadFlag", "MedicalListError", "PostboxError",
               "ZipNotKept", "TooManyPages"}
HANDED_WORDS = {"what", "why", "kind", "code"}


def _fixed_code(node):
    """True when a code is written in the source: a string, a constant's
    name, one of the names above or another stop's own code."""
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and bool(node.value)
    if isinstance(node, ast.Name):
        return node.id in HANDED_WORDS or node.id.isupper()
    if isinstance(node, ast.Attribute):
        return node.attr == "code"
    if isinstance(node, ast.BinOp):
        return _fixed_code(node.left) and _fixed_code(node.right)
    if isinstance(node, ast.BoolOp):
        return all(map(_fixed_code, node.values))
    if isinstance(node, ast.JoinedStr):
        return all(_fixed_code(v.value if isinstance(v, ast.FormattedValue) else v) for v in node.values)
    return isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_zip_code"


def _stops_without_a_fixed_code(tree):
    for call in ast.walk(tree):
        if isinstance(call, ast.Call) and (getattr(call.func, "id", "") or getattr(
                call.func, "attr", "")) in CODED_STOPS:
            code = [k.value for k in call.keywords if k.arg == "code"]
            if not code or not _fixed_code(code[0]):
                yield call


def test_every_list_stop_names_its_check_in_fixed_words():
    lines, seen = [], 0
    for app in CODED:
        for path in sorted((APPS / app).glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            lines += [f"{path.relative_to(APPS)}:{c.lineno}" for c in _stops_without_a_fixed_code(tree)]
            seen += 1
    assert seen >= 2 * len(CODED)
    assert not lines, "Give these stops a code of fixed words:\n" + "\n".join(lines)


@pytest.mark.parametrize("raised, found", [
    ("ListStopped('a row reads %r' % label)", True),
    ("ListStopped('x', code=str(e))", True),
    ("ListStopped('x', code='a row reads %s' % label)", True),
    ("ListStopped('x', code=f'read {e}')", True),
    ("ListStopped(code='a row reads no month')", False),
    ("site.ListStopped('x', code='%s is turned off' % what)", False),
    ("ListStopped(str(stop), docs, code=stop.code)", False),
])
def test_a_stop_with_no_fixed_code_is_found(raised, found):
    assert bool(list(_stops_without_a_fixed_code(ast.parse(raised)))) is found


def test_no_core_log_call_is_handed_a_file_folder_or_address():
    assert names_offenders() == []


def test_no_core_print_names_a_file_folder_or_address():
    assert _print_names_offenders() == []


def test_every_allowed_print_is_still_there():
    """An entry that no longer matches a print is dropped, not kept."""
    seen = set()
    for path in CORE.rglob("*.py"):
        for f in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                    isinstance(c, ast.Call) and _is_print(c) and any(_holds_a_name(a) for a in c.args)
                    for c in ast.walk(f)):
                seen.add((path.name, f.name))
    assert PRINTS_THAT_NAME_A_FILE <= seen


CASES = [
    "log.info('x %s', e)",
    "print('x (%s)' % e)",
    "log.info(f'x {e}')",
    "log.info(f'x {e!r}')",
    "log.info(f'x {str(e)}')",
    "log.info('x %s' % e)",
    "log.info('x %s' % (e,))",
    "log.info('x {}'.format(e))",
    "log.info('x ' + str(e))",
    "log.info('x ' + repr(e))",
    "log.info('x %s', str(e))",
    "log.exception('x')",
    "log.info('x', exc_info=True)",
    "msg = 'x %s' % e\n    log.info(msg)",
    "msg = f'x {e}'\n    log.info('y %s', msg)",
    "text = str(e)\n    msg = 'failed ' + text\n    log.info(msg)",
    "text = f'{e}'\n    detail = '%s' % text\n    msg = ''\n    msg += '{}'.format(detail)\nprint(msg)",
]
CLEAN = [
    "def g(): m = str(e)\n    def h():\n        m = 1\n        log.info(m)",
    "kind = failure.error_kind(e)\n    msg = 'failed ' + kind\n    log.info(msg)",
    "kind = type(e).__name__\n    msg = f'failed {kind}'\n    print(msg)",
    "log.info('x %s', type(e).__name__)",
    "log.info(f'x {type(e).__name__}')",
    "log.info('x %s', error_kind(e))",
    "log.info('x %s', e.errno)",
]
# Check each route with exception text and with both safe descriptions.
for body in (
    "def g():\n        m = str(VALUE)\n        msg = m\n        log.info(msg)",
    "async def g():\n        m = str(VALUE)\n        log.info(m)",
    "f = lambda: ((m := str(VALUE)), print(m))",
    "l.extend([str(VALUE)])\n    log.info(l)",
    "l.insert(0, str(VALUE))\n    log.info(l)",
    "s.add(str(VALUE))\n    log.info(s)",
    "d.update(k=str(VALUE))\n    log.info(d)",
    "d.setdefault(k, str(VALUE))\n    log.info(d)",
    "def g(): log.info(VALUE)",
    "f = lambda: log.info(VALUE)",
    "m = str(VALUE)\nlog.info(m)",
    "a, b = str(VALUE), 1\n    log.info(a)",
    "self.m = str(VALUE)\n    log.info(self.m)",
    "d['k'] = str(VALUE)\n    log.info(d['k'])",
    "if (m := str(VALUE)): log.info(m)",
    "for m in [str(VALUE)]: log.info(m)",
    "with open(str(VALUE)) as fh: log.info(fh)",
    "l.append(str(VALUE))\n    log.info(l)",
):
    CASES.append(body.replace("VALUE", "e"))
    CLEAN.extend(body.replace("VALUE", kind) for kind in ("type(e).__name__", "failure.error_kind(e)"))


NAMES = ["log.info('x %s', page.url)", "msg = str(path)\nlog.info(msg)", "m = path.as_posix()\nprint(m)", "m = f'a {url}'\nlog.info('x %s', m)", "log.info('x %s', Path(value).name)", "log.info('x %s', a.b.stem)", "log.info('saved %s' % path)", "log.info('saved {}'.format(path))", "print('x %s' % p.name)", "log.info('x %s', p.name)", "log.info('x %s', url)", "log.info(f'x {p.stem}')",
         "log.info('x %s', str(path))", "log.info('x %s', redact(href)[:80])",
         "log.info('x %s', Path(a).parent)"]


def _handler(body):
    return ast.parse("try:\n    pass\nexcept OSError as e:\n    %s\n" % body)


@pytest.mark.parametrize("body", CASES)
def test_the_census_catches(body):
    assert _census(_handler(body))


@pytest.mark.parametrize("body", CLEAN)
def test_the_census_lets_a_kind_through(body):
    assert not _census(_handler(body))


@pytest.mark.parametrize("body", NAMES)
def test_the_name_rule_catches(body):
    tree = ast.parse("def f():\n" + "".join("    %s\n" % l for l in body.splitlines()))
    assert any(_call_names_a_name(c, built) for f, c, built in _calls_with_what_was_built(tree)
               if f is not None)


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


def _quiet_of(caplog):
    assert "/home/alex" not in caplog.text and "Statements" not in caplog.text
    assert "2026-11-30" not in caplog.text


def test_a_delivery_failure_keeps_the_path_out_of_the_log(caplog, tmp_path):
    from paperpull_core import delivery

    def draw(staged):
        raise OSError(13, "Permission denied", PATH)
    with caplog.at_level(logging.DEBUG):
        delivery.render(None, draw, tmp_path / "Statement 2026-11-30.pdf")
    assert "rendering the document failed: PermissionError" in caplog.text
    _quiet_of(caplog)


def test_an_archive_that_cannot_be_opened_keeps_its_name_out_of_the_log(caplog, tmp_path):
    from paperpull_core import receipt_pdf
    bad = tmp_path / "Statement 2026-11-30.zip"
    bad.write_bytes(b"not an archive")
    with caplog.at_level(logging.DEBUG):
        receipt_pdf.open_zip(bad, set_aside=tmp_path / "aside")
    assert "could not open the archive: BadZipFile" in caplog.text
    assert "2026-11-30" not in caplog.text and "Statement" not in caplog.text


SECRET_URL = "https://123456789.newrez.com/statements/2026-11-30.pdf?id=77&token=abc"


def _no_address(text):
    for secret in ("newrez", "123456789", "statements", "2026-11-30", "token", "id=77",
                   "/home/alex", "Statements", "https", "refused"):
        assert secret not in text


def test_a_fetch_that_fails_names_no_address(caplog, monkeypatch):
    from types import SimpleNamespace
    from paperpull_core import capture

    def boom(*a, **k):
        raise OSError(13, "refused " + SECRET_URL, PATH)
    monkeypatch.setattr(capture.redirects, "get", boom)
    page = SimpleNamespace(context=SimpleNamespace(request=None))
    with caplog.at_level(logging.DEBUG):
        assert capture.fetch_pdf(page, SECRET_URL, lambda u: True) is None
    assert "a document fetch failed: PermissionError" in caplog.text
    _no_address(caplog.text)


def test_asking_again_that_fails_names_no_address(caplog, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from paperpull_core import capture

    def boom(*a, **k):
        raise OSError(13, "refused " + SECRET_URL, PATH)
    monkeypatch.setattr(capture.intake, "evaluate", boom)
    page = SimpleNamespace(url="https://www.newrez.com/home")
    with caplog.at_level(logging.DEBUG):
        assert capture.ask_again(page, [("GET", SECRET_URL)], tmp_path / "x.pdf", lambda u: True) is False
    assert "asking again failed: PermissionError" in caplog.text
    _no_address(caplog.text)


def test_asking_again_that_gives_nothing_names_no_address(caplog, monkeypatch, tmp_path):
    from types import SimpleNamespace
    from paperpull_core import capture
    monkeypatch.setattr(capture.intake, "evaluate", lambda *a, **k: "")
    monkeypatch.setattr(capture.intake, "decode", lambda b: b"")
    page = SimpleNamespace(url="https://www.newrez.com/home")
    with caplog.at_level(logging.DEBUG):
        assert capture.ask_again(page, [("GET", SECRET_URL)], tmp_path / "x.pdf", lambda u: True) is False
    assert "asking again gave no document" in caplog.text
    _no_address(caplog.text)


def test_a_first_download_that_cannot_start_prints_the_kind_and_no_path(monkeypatch, capsys):
    from paperpull_core import browser

    def cannot(*a, **k):
        raise OSError(2, "no such file", PATH)
    monkeypatch.setattr(browser, "bundled_chromium_present", lambda: False)
    monkeypatch.setattr(browser, "browser_install_command", lambda: ["x"])
    monkeypatch.setattr(browser.subprocess, "call", cannot)
    assert browser.fetch_bundled_chromium(assume_yes=True) is False
    said = capsys.readouterr().out
    assert "Could not start the download (FileNotFoundError)" in said
    assert "/home/alex" not in said and "no such file" not in said


def test_a_browser_that_would_not_start_prints_the_kind_and_no_path(monkeypatch, capsys, tmp_path):
    from paperpull_core import browser

    def cannot(*a, **k):
        raise OSError(13, "refused", PATH)
    monkeypatch.setattr(browser.subprocess, "Popen", cannot)
    monkeypatch.setattr(browser, "signin_address_ok", lambda url: True)
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    assert browser._launch("/x/chrome", "Chrome", tmp_path / "p", "9222", "https://bank.example/") is None
    said = capsys.readouterr().out
    assert "Chrome would not start (PermissionError)" in said
    assert "/home/alex" not in said and "refused" not in said
