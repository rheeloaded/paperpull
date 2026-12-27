"""Every app's Diagnose, journal and failure file read its tab through the
core's address check (#453).

Diagnose's survey reads a tab only at an address the app reads (#431). Its
detailed file, the screenshot some apps take beside it, a journal checkpoint
and a failure file read whatever the tab showed. The check is in the core
now (failure.read_tab, Journal, tabs.TabReads), and this holds every app to
going through it, in two ways.

By its source. The journal is made with the check the app's survey is given,
the failure file is given it, every screenshot is taken through a TabReads
made with it, and every detailed file is settled by that TabReads before it
is written.

By running it. Each app's Diagnose is run through main() with a made-up
config, no browser and a tab at an address the app does not read. Whatever
opens the provider's page before the look is replaced, since the tab is
where it would have landed. Nothing but its address may then be asked of
the tab. The detailed file has to say the tab was not read and why, no
picture may be left, and the run has to end as one that read nothing.
Every word here is made up.
"""
import ast
import importlib
import json
import sys
import types
from pathlib import Path

import pytest

from paperpull_core import run_reporting

REPO = Path(__file__).resolve().parents[2]
AWAY = "https://signon.elsewhere.test/login?next=documents"
WHY = "the tab was not at an address this app reads"


def entry_of(app: Path):
    found = sorted(app.glob("*_docs.py")) + sorted(app.glob("*_receipts.py"))
    return found[0] if found else None


APPS = sorted(d for d in (REPO / "apps").iterdir()
              if d.is_dir() and not d.name.startswith(("_", ".")) and entry_of(d))

# The two whose Diagnose reads two tabs, each through a TabReads of its
# own, in a method that hands back that tab's part of the one file.
TWO_TABS = {"apple", "uber"}
# Whose pages are on more addresses than it may ask for (#431).
ON_SITE = {"poppins", "ukg"}


def tree_of(app: Path) -> ast.Module:
    return ast.parse(entry_of(app).read_text(encoding="utf-8"))


def calls(node, name: str) -> list:
    return [n for n in ast.walk(node) if isinstance(n, ast.Call) and ast.unparse(n.func) == name]


def given(call: ast.Call) -> dict:
    return {k.arg: ast.unparse(k.value) for k in call.keywords}


def named(text: str) -> str:
    """getattr(site, 'is_safe_url', None) and site.is_safe_url name one check."""
    if text.startswith("getattr(site, ") and text.endswith(", None)"):
        return "site." + text[len("getattr(site, "):-len(", None)")].strip("'\"")
    return text


def requests_check(tree) -> str:
    """The check the app's Requests is made with."""
    made = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and ast.unparse(n.func).endswith("Requests") and len(n.args) == 2]
    assert len(made) == 1, [ast.unparse(n)[:80] for n in made]
    return named(ast.unparse(made[0].args[1]))


def survey_check(tree) -> str:
    """The check the app's survey reads its tab by: the one it is handed, or
    the one its requests were made with."""
    found = set()
    for call in calls(tree, "failure.write_survey"):
        kw = given(call)
        assert "is_safe_url" in kw or kw.get("requests") == "self._requests", ast.unparse(call)[:120]
        found.add(kw.get("is_safe_url") or requests_check(tree))
    assert len(found) == 1, found
    return found.pop()


def looks(tree) -> list:
    """The functions of the app that make a TabReads, Diagnose's looks."""
    return [fn for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
            and calls(fn, "tabs.TabReads")]


def readers(fn) -> set:
    """The names a function keeps its TabReads under."""
    return {t.id for n in ast.walk(fn) if isinstance(n, ast.Assign)
            and isinstance(n.value, ast.Call) and ast.unparse(n.value.func) == "tabs.TabReads"
            for t in n.targets if isinstance(t, ast.Name)}


def blocks(fn):
    for owner in ast.walk(fn):
        for field in ("body", "orelse", "finalbody"):
            block = getattr(owner, field, None)
            if isinstance(block, list):
                yield block


# -- by its source -----------------------------------------------------------------

def test_no_app_is_left_out():
    assert len(APPS) >= 128
    assert {d.name for d in APPS} >= TWO_TABS | ON_SITE


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_the_survey_reads_by_a_check_of_the_sites_own(app):
    check = survey_check(tree_of(app))
    assert check == ("site.is_on_site" if app.name in ON_SITE else "site.is_safe_url")


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_the_journal_is_made_with_the_surveys_check(app):
    """So every checkpoint of the run asks it (Journal.checkpoint)."""
    tree = tree_of(app)
    made = calls(tree, "Journal")
    assert len(made) == 1, "%s makes %d journals" % (app.name, len(made))
    assert given(made[0]).get("is_safe_url") == survey_check(tree), ast.unparse(made[0])


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_the_failure_file_is_given_the_surveys_check(app):
    """Handed over by name, so the file reads the provider's page whether
    or not the run's requests were ever made, as in a test that stands in
    for App.page, and reads no other."""
    tree = tree_of(app)
    written = [c for c in calls(tree, "failure.write_failure") if "page" in given(c)]
    assert written, "%s writes no failure file of its tab" % app.name
    for call in written:
        assert given(call).get("is_safe_url") == survey_check(tree), \
            "%s: %s" % (app.name, ast.unparse(call)[:160])


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_every_look_is_made_with_the_surveys_check(app):
    tree = tree_of(app)
    made = calls(tree, "tabs.TabReads")
    assert made, "%s's Diagnose makes no TabReads" % app.name
    for call in made:
        assert len(call.args) == 2 and not call.keywords, ast.unparse(call)
        assert ast.unparse(call.args[1]) == survey_check(tree), ast.unparse(call)
    diagnose = [fn for fn in ast.walk(tree)
                if isinstance(fn, ast.FunctionDef) and fn.name == "cmd_diagnose"]
    assert len(diagnose) == 1
    if app.name in TWO_TABS:
        # Each tab's part is read in a method of its own, which Diagnose calls.
        parts = {fn.name for fn in looks(tree)}
        called = {n.func.attr for n in ast.walk(diagnose[0]) if isinstance(n, ast.Call)
                  and isinstance(n.func, ast.Attribute) and ast.unparse(n.func.value) == "self"}
        assert len(parts) == 2 and parts <= called, parts
    else:
        assert diagnose[0] in looks(tree), "%s's Diagnose makes no TabReads" % app.name


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_every_look_asks_before_it_reads(app):
    """Each TabReads is asked, by sure() or reads(), in the function that
    made it. That it is asked before anything is read of the tab is held by
    running it, below."""
    for fn in looks(tree_of(app)):
        names = readers(fn)
        assert names, "%s %s keeps its TabReads under no name" % (app.name, fn.name)
        for name in names:
            asked = calls(fn, name + ".sure") + calls(fn, name + ".reads")
            assert asked, "%s %s never asks %s" % (app.name, fn.name, name)


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_every_screenshot_is_taken_through_the_check(app):
    """No page is asked for a picture of itself but by a TabReads, in the
    app's engine or its site module."""
    taken = 0
    for path in sorted(p for p in app.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            mine = readers(fn)
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                        and n.func.attr == "screenshot":
                    taken += 1
                    assert ast.unparse(n.func.value) in mine, \
                        "%s %s: %s" % (path.name, fn.name, ast.unparse(n)[:100])
        shots = sum(1 for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                    and n.attr == "screenshot")
        assert shots == sum(1 for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef)
                            for n in ast.walk(fn) if isinstance(n, ast.Call)
                            and isinstance(n.func, ast.Attribute) and n.func.attr == "screenshot"
                            and ast.unparse(n.func.value) in readers(fn)), path.name
    assert taken >= 0


def test_the_apps_that_take_a_screenshot_are_still_found():
    """Thirty did when this was written, so a census that found none is not
    mistaken for one that passed."""
    taking = [d.name for d in APPS if calls(tree_of(d), "tab.screenshot")]
    assert len(taking) >= 29, taking


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_every_detailed_file_is_settled_by_its_look_before_it_is_written(app):
    """In a look, write_shaped(out, info, words) comes straight after
    tab.keep(info), or info = tab.keep(...), so a file never holds what was
    read of a tab the check refused. A part of a file made from two tabs is
    handed back through keep() by the method that read it."""
    tree = tree_of(app)
    checked = 0
    for fn in looks(tree):
        names = readers(fn)
        for block in blocks(fn):
            for i, stmt in enumerate(block):
                if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
                        and ast.unparse(stmt.value.func) == "write_shaped"):
                    continue
                what = ast.unparse(stmt.value.args[1])
                before = ast.unparse(block[i - 1]) if i else ""
                assert any(before == "%s.keep(%s)" % (r, what)
                           or before.startswith("%s = %s.keep(" % (what, r)) for r in names), \
                    "%s %s writes %s after %r" % (app.name, fn.name, what, before[:80])
                checked += 1
        # No write of a look's is anywhere but a statement of its own.
        assert len(calls(fn, "write_shaped")) == sum(
            1 for block in blocks(fn) for stmt in block
            if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)
            and ast.unparse(stmt.value.func) == "write_shaped"), fn.name
        if app.name in TWO_TABS:
            (name,) = names
            asked = min(c.lineno for c in calls(fn, name + ".reads") + calls(fn, name + ".sure"))
            later = [n for n in ast.walk(fn) if isinstance(n, ast.Return) and n.lineno > asked]
            assert later and all(isinstance(n.value, ast.Call)
                                 and ast.unparse(n.value.func) == name + ".keep" for n in later), \
                "%s %s hands back a part it did not settle" % (app.name, fn.name)
            checked += len(later)
    assert checked, "%s's Diagnose settles nothing" % app.name


# -- by running it -----------------------------------------------------------------

class Elsewhere:
    """A tab at an address no app reads. Its address may be asked, whether it
    is closed, and it may be listened to, which the requests census does to
    every tab and which reads nothing of the page. Anything else asked of it
    is written down and refused."""
    url = AWAY

    def __init__(self):
        self.asked = []

    def is_closed(self):
        return False

    def on(self, *_a, **_k):
        return None

    remove_listener = on
    # Taking the app's own write guard off the tab as it closes, which reads
    # nothing of the page either.
    unroute_all = on

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        self.asked.append(name)
        raise AssertionError("%s was asked of a tab the app does not read" % name)


def load(app: Path):
    for name in [m for m in list(sys.modules)
                 if m.endswith(("_docs", "_receipts", "_site")) or m == "storage"]:
        del sys.modules[name]
    sys.path.insert(0, str(app))
    try:
        return importlib.import_module(entry_of(app).stem)
    finally:
        sys.path.pop(0)


def opened_before_the_look(app: Path) -> dict:
    """The site functions each look calls before it first asks its TabReads,
    which open the provider's page. Each with whether its answer is kept as
    the state of the page, which a look that goes on needs to be READY."""
    found = {}
    for fn in looks(tree_of(app)):
        asked = [c.lineno for name in readers(fn)
                 for c in calls(fn, name + ".sure") + calls(fn, name + ".reads")]
        for n in ast.walk(fn):
            value = n.value if isinstance(n, (ast.Assign, ast.Expr)) else None
            if not (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
                    and ast.unparse(value.func.value) == "site"):
                continue
            if value.func.attr[:1].isupper():
                continue    # a listener made for the tab, which reads no page
            if any(line < value.lineno and _same_look(fn, line, value.lineno) for line in asked):
                continue    # past a check of its own look, so never reached here
            if any(value.lineno < line and _same_look(fn, value.lineno, line) for line in asked):
                state = isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "state"
                found[value.func.attr] = found.get(value.func.attr, False) or state
    return found


def _same_look(fn, opened: int, asked: int) -> bool:
    """Whether a call sits in the same try statement as the check after it,
    or in none, so a later look's own opening is found beside its own check."""
    def holder(line):
        held = [t for t in ast.walk(fn) if isinstance(t, ast.Try)
                and t.body[0].lineno <= line <= t.body[-1].end_lineno]
        return min(held, key=lambda t: t.end_lineno - t.lineno) if held else None
    a, b = holder(opened), holder(asked)
    return a is b or a is None or b is None or any(a is t for t in ast.walk(b)) or any(
        b is t for t in ast.walk(a))


def not_read(found) -> bool:
    return isinstance(found, dict) and found.get("tab_not_read") is True and found.get("why") == WHY


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_a_diagnose_of_a_tab_at_another_address_reads_nothing_of_it(
        app, tmp_path, monkeypatch, capsys):
    mod = load(app)
    site = mod.site
    example = app / "config.example.json"
    config = json.loads(example.read_text(encoding="utf-8")) if example.exists() else {}
    config.update({"owner": "Dana Example", "output_dir": str(tmp_path / "out"),
                   "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
                   "delay_min_seconds": 0, "delay_max_seconds": 0})
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(config), encoding="utf-8")
    import playwright.sync_api as sync_api

    def no_browser(*_args, **_kwargs):
        raise AssertionError("nothing here starts a browser")
    monkeypatch.setattr(sync_api, "sync_playwright", no_browser)
    monkeypatch.setattr("builtins.input", lambda *_a, **_k: (_ for _ in ()).throw(EOFError()))

    tab = Elsewhere()

    def page(self, *_a, **_k):
        # As the app's own page() does, so its survey and its failure file
        # have the check its requests hold.
        self._work_page = tab
        self.requests
        return tab
    monkeypatch.setattr(mod.App, "page", page)
    for other in ("eats_page", "store_page"):
        if hasattr(mod.App, other):
            monkeypatch.setattr(mod.App, other, lambda self, *_a, **_k: tab)

    opened = []
    for name, state in opened_before_the_look(app).items():
        def stand_in(*_a, _name=name, _state=state, **_k):
            opened.append(_name)
            return site.READY if _state else True
        monkeypatch.setattr(site, name, stand_in)
    # A receipt app reads its list before the look, and takes a purchase
    # from it to open. Neither is the look, so one is handed over.
    if hasattr(mod.App, "cmd_discover"):
        monkeypatch.setattr(mod.App, "cmd_discover", lambda self, *_a, **_k: {})
    if "_select_purchases" in ast.unparse(tree_of(app)):
        bought = types.SimpleNamespace(key="k1", order_number="N1", notes="")
        monkeypatch.setattr(mod.App, "_select_purchases", lambda self, *_a, **_k: [bought])

    capsys.readouterr()
    try:
        code = mod.main(["--config", str(cfg), "--diagnose"])
    except SystemExit as ended:
        code = ended.code
    said = " ".join(capsys.readouterr().out.split())

    assert tab.asked == [], "%s asked %s of the tab. %s" % (app.name, tab.asked, said[-600:])
    out = tmp_path / "out"
    assert not sorted(out.rglob("*.png")), "a picture was left"
    detailed = sorted(out.rglob("diagnose-*.json"))
    assert detailed, said[-1500:]
    for path in detailed:
        info = json.loads(path.read_text(encoding="utf-8"))
        if app.name in TWO_TABS:
            parts = [v for v in info.values() if isinstance(v, dict)]
            assert len(parts) == 2 and all(not_read(p) for p in parts), info
        else:
            assert not_read(info), (path.name, info)
    assert "did not read the open tab" in said, said[-1500:]
    # A report that read nothing, never Support report saved.
    assert code == run_reporting.NOTHING_READ, (code, said[-1500:])
    for path in sorted(out.rglob("survey-diagnose-*.json")):
        report = json.loads(path.read_text(encoding="utf-8"))
        assert "page" not in report and "selectors" not in report
        assert report["extra"]["tab_off_the_providers_site"] is True
        assert report["extra"]["page_not_read"] == WHY
        for entry in (report.get("journal") or {}).get("entries") or []:
            if entry.get("kind") == "checkpoint":
                assert entry.get("not_read") == WHY and "watching" not in entry
    if app.name in TWO_TABS:
        return
    # What opens the page was reached, so the look got as far as its check.
    assert opened or not opened_before_the_look(app), said[-600:]
