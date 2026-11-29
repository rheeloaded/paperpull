"""No app or core module closes a tab but through closing_tabs (#221).

Playwright's Page.close() waits until the browser says the tab is gone, with
no time limit, and a Wells Fargo run on 0.71.0 sat for minutes after its
statement was in its folder, its record never written, waiting on it.
closing_tabs asks the browser to close a tab and waits at most a few
seconds for all the tabs one call closes. Sixty-eight closes of a tab in
forty-eight files went over to it, and this keeps every later one there.

Names do not tell a tab from anything else that closes (pdf_reader's page is
a pdfplumber page, TreasuryDirect's p an HTML parser, and a tab can be
called obj), so every .close() found is flagged, and passes only when it is
named below as something that is not a tab, with the reason. A name a tab
goes by is never let through for every file, only for the one file where it
is not a tab. Besides calls, a close handed on uncalled, getattr(x,
"close"), contextlib.closing, and a script or a debugging address that
closes a tab (window.close, Target.closeTarget, Page.close, /json/close)
are flagged too, outside closing_tabs itself and testkit, the tests' own.
"""
import ast
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "core"))

# The folders an app keeps beside its own code that hold no code of its own,
# and the copies a build or an install leaves beside it
# (test_no_census_reads_a_copy_a_build_made).
NOT_CODE = {"tests", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules",
            "build", "dist", "site-packages"}

# The module every tab close goes through, and testkit, which is the tests'
# own and closes the tabs it opened through the browser's debugging address.
OWN = {"core/paperpull_core/closing_tabs.py", "core/paperpull_core/testkit.py"}

# Receivers that are never a tab, in any file, and why. Each app has them.
NEVER_A_TAB = {
    "self": "an app or a helper closing itself, at the end of a run",
    "app": "the app, closed at the end of main()",
    "self._context": "the persistent context of a browser the app launched itself, "
                     "a context and not a tab, out of #221's scope",
}
# Every other close that is not of a tab, by file and name, how many there
# are, and why. A name a tab goes by (p, page) is let through only here, in
# the one file where it is not a tab.
NOT_A_TAB_HERE = {
    ("apps/alpaca/alpaca_docs.py", "self.run"): (1, "Alpaca's run object"),
    ("apps/alpaca/alpaca_site.py", "_open(page, run or Run())"): (1, "Alpaca's opened list, its listener let go"),
    ("apps/alpaca/alpaca_site.py", "opened"): (2, "Alpaca's opened list, its listener let go"),
    ("apps/pge/pge_docs.py", "self._browser"): (1, "PG&E's browser of its own, in its launch mode"),
    ("apps/poppins/poppins_site.py", "r"): (1, "an HTMLParser, not a browser tab"),
    ("apps/sonic/sonic_site.py", "parser"): (1, "an HTML parser"),
    ("apps/treasurydirect/treasurydirect_site.py", "p"): (1, "an HTMLParser, not a browser tab"),
    ("core/paperpull_core/browser.py", "os"): (3, "file descriptors"),
    ("core/paperpull_core/browser.py", "s"): (1, "a socket the launcher probed a port with"),
    ("core/paperpull_core/browser.py", "said"): (1, "the file a browser's start-up words go to"),
    ("core/paperpull_core/pdf_reader.py", "os"): (1, "a file descriptor"),
    ("core/paperpull_core/pdf_reader.py", "page"): (1, "a pdfplumber page, not a browser tab"),
    ("core/paperpull_core/pdf_reader.py", "stream"): (1, "a file stream pypdf read"),
    ("core/paperpull_core/receipt_pdf.py", "browser"): (1, "a browser of its own, launched for a drawing"),
    ("core/paperpull_core/receipt_pdf.py", "ctx"): (2, "the fresh inert context, a context and not a tab, "
                                                       "out of #221's scope"),
    ("core/paperpull_core/receipt_pdf.py", "f"): (1, "a file"),
    ("core/paperpull_core/shared_folder.py", "os"): (4, "file descriptors"),
    ("core/paperpull_core/storage.py", "os"): (1, "a file descriptor"),
}
TAB_NAMES = {"page", "p", "tab", "tabs", "extra", "pop", "popup", "obj", "self._work_page", "work_page"}

# Words in a string that close a tab some other way.
CLOSING_WORDS = ("window.close", "Target.closeTarget", "Page.close", "/json/close")

# The helper's names.
HELPERS = {"close_tab", "close_tabs"}


def sources():
    """Every Python file of the apps and the core, tests and environments left out."""
    roots = sorted(p for p in (REPO / "apps").iterdir() if p.is_dir() and not p.name.startswith((".", "_")))
    roots.append(REPO / "core" / "paperpull_core")
    for root in roots:
        for here, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in NOT_CODE and not d.startswith("."))
            for name in sorted(files):
                if name.endswith(".py"):
                    yield Path(here) / name


def findings_in(rel: str, text: str):
    """(line, what, receiver) for every way `text` closes something, and
    the number of helper calls."""
    tree = ast.parse(text, filename=rel)
    found, helped = [], 0
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if name in HELPERS:
                helped += 1
            if name == "getattr" and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) \
                    and node.args[1].value == "close":
                found.append((node.lineno, "getattr close", ast.unparse(node.args[0])))
            if name == "closing":
                found.append((node.lineno, "closing()", ""))
        if isinstance(node, ast.Attribute) and node.attr == "close":
            how = "call" if id(node) in called else "handed on"
            found.append((node.lineno, how, ast.unparse(node.value)))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and any(w in node.value for w in CLOSING_WORDS):
            # A docstring or a comment-like string naming the words is not a close.
            found.append((node.lineno, "string", node.value[:60]))
    return found, helped


def _docstrings(tree) -> set:
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and node.body and isinstance(node.body[0], ast.Expr) \
                and isinstance(node.body[0].value, ast.Constant) \
                and isinstance(node.body[0].value.value, str):
            out.add(node.body[0].value.lineno)
    return out


def census():
    """(unexplained, files read, closes seen, helper calls outside closing_tabs
    and testkit, times each entry was met)."""
    bad, files, seen, helped, used = [], 0, 0, 0, {}
    for path in sources():
        rel = path.relative_to(REPO).as_posix()
        text = path.read_text(encoding="utf-8-sig")
        files += 1
        found, h = findings_in(rel, text)
        if rel in OWN:
            continue
        helped += h
        docs = _docstrings(ast.parse(text))
        for line, what, recv in found:
            if what == "string" and line in docs:
                continue
            seen += 1
            if what in ("call", "handed on", "getattr close") and recv in NEVER_A_TAB \
                    and recv not in TAB_NAMES:
                used[recv] = used.get(recv, 0) + 1
                continue
            if (rel, recv) in NOT_A_TAB_HERE:
                used[(rel, recv)] = used.get((rel, recv), 0) + 1
                continue
            bad.append("%s:%d %s %s" % (rel, line, what, recv))
    return bad, files, seen, helped, used


def test_every_tab_is_closed_through_closing_tabs():
    bad, files, seen, helped, used = census()
    assert files >= 300, "read only %d files, so the walk no longer finds the apps" % files
    assert seen >= 350, "saw only %d closes, so the reader no longer finds them" % seen
    assert helped >= 65, "only %d calls of closing_tabs, where the tab closes moved" % helped
    assert not bad, ("these close a tab, or something that may be one, without "
                     "closing_tabs, which never waits on it for good (#221). Use "
                     "closing_tabs.close_tab or close_tabs, or name it here as not a tab "
                     "with the reason.\n  " + "\n  ".join(bad))


def test_every_name_let_through_is_met_as_often_as_it_says():
    _, _, _, _, used = census()
    stale = sorted(k for k in NEVER_A_TAB if not used.get(k))
    off = sorted("%s met %d times, said %d" % (k, used.get(k, 0), n)
                 for k, (n, _) in NOT_A_TAB_HERE.items() if used.get(k, 0) != n)
    assert not stale and not off, ("take out or correct these, so an entry hides no "
                                   "tab close that came later. %s %s" % (stale, off))


def test_no_name_a_tab_goes_by_is_let_through_everywhere():
    assert not set(NEVER_A_TAB) & TAB_NAMES


def test_the_reader_finds_every_way_to_close_a_tab():
    text = "\n".join([
        "extra.close()",
        "p.close(run_before_unload=False)",
        "getattr(tab, 'close')()",
        "shut = tab.close",
        "cdp.send('Target.closeTarget', {'targetId': t})",
        "page.evaluate('window.close()')",
        "urlopen(base + '/json/close/' + tid)",
        "with closing(tab):\n    pass",
        "close_tab(extra)",
    ])
    found, helped = findings_in("apps/x/x_site.py", text)
    kinds = sorted(what for _, what, _ in found)
    assert helped == 1
    # getattr(tab, 'close')() is read twice, as getattr and not as an
    # attribute, so eight ways give these.
    assert kinds == sorted(["call", "call", "getattr close", "handed on", "string", "string",
                            "string", "closing()"]), kinds


def test_the_census_names_a_bare_close_put_back():
    """Wells Fargo's capture as it was, put back into a copy of the tree,
    fails the census naming it."""
    src = (REPO / "apps" / "wellsfargo" / "wellsfargo_site.py").read_text(encoding="utf-8-sig")
    assert "close_tabs([p for p in ctx.pages if p not in before])" in src
    old = src.replace("close_tabs([p for p in ctx.pages if p not in before])",
                      "for extra in [p for p in ctx.pages if p not in before]:\n"
                      "            extra.close()", 1)
    found, _ = findings_in("apps/wellsfargo/wellsfargo_site.py", old)
    assert any(what == "call" and recv == "extra" for _, what, recv in found)
