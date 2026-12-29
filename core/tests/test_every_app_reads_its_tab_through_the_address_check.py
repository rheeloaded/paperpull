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

And the other way about (review of #453). The same Diagnose is run from a
new tab of the run's own, still blank, which is what a run is handed when
none of the person's tabs is on the provider's site. Whatever the look
calls before its check that can load a page by its address is taken to
have landed on the provider's page, and the look's first check then has to
let it read. An app whose Diagnose used to take such a tab to the provider
by a call made after the check now reads nothing, and fails here. The apps
whose Diagnose never took a blank tab anywhere are named, each with why.
Every word here is made up.
"""
import ast
import functools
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
# Whose platform serves many agencies at one address, of which the app reads
# only the person's own agency's portal (municipalonlinepayments_site.on_agency).
ON_AGENCY = {"municipalonlinepayments"}


def check_of(app) -> str:
    """The name of the check in the app's site module its survey reads by."""
    if app.name in ON_SITE:
        return "is_on_site"
    if app.name in ON_AGENCY:
        return "on_agency"
    return "is_safe_url"
# Whose Diagnose is still the one before #453, so its detailed file reads
# the tab as it did. Each opens its provider's page from a blank tab of the
# run's own in the middle of its look, and a check before or after that look
# either read nothing of a signed in account or asked the provider again
# (review of #453). Their journal and failure file are held to the check as
# every app's are. Left for a change of their own.
KEEPS_ITS_OLD_DIAGNOSE = {"check24", "fairfaxwater", "united"}
LOOKED = [d for d in APPS if d.name not in KEEPS_ITS_OLD_DIAGNOSE]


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
    assert {d.name for d in APPS} >= TWO_TABS | ON_SITE | ON_AGENCY
    assert {d.name for d in APPS} >= KEEPS_ITS_OLD_DIAGNOSE


@pytest.mark.parametrize("app", [d for d in APPS if d.name in KEEPS_ITS_OLD_DIAGNOSE],
                         ids=lambda d: d.name)
def test_the_apps_that_keep_their_old_diagnose_still_do(app):
    """So the set above is taken out the day one of them is given a look."""
    assert not looks(tree_of(app)), app.name


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_the_survey_reads_by_a_check_of_the_sites_own(app):
    check = survey_check(tree_of(app))
    assert check == "site." + check_of(app)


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


@pytest.mark.parametrize("app", LOOKED, ids=lambda d: d.name)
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


@pytest.mark.parametrize("app", LOOKED, ids=lambda d: d.name)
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


@pytest.mark.parametrize("app", LOOKED, ids=lambda d: d.name)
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


@pytest.mark.parametrize("app", LOOKED, ids=lambda d: d.name)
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


def own_modules(app: Path) -> list:
    """The trees of the app's own modules, its tests left out."""
    return [ast.parse(path.read_text(encoding="utf-8")) for path in sorted(app.glob("*.py"))]


def answers_of(app: Path) -> dict:
    """What each function of the app's own modules says it answers with,
    by its name. A name two functions share is given both."""
    found = {}
    for tree in own_modules(app):
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef):
                found.setdefault(fn.name, set()).add(ast.unparse(fn.returns) if fn.returns else "")
    return found


def stood_in_before_the_check(tree, answers: dict) -> dict:
    """The site functions each look calls before it first asks its
    TabReads, which open the provider's page, and which this file answers
    for. Each with whether its answer is kept as the state of the page,
    which a look that goes on needs to be READY.

    Only a call whose answer cannot be the page's is answered for: one
    whose answer is thrown away, one kept as `state`, the app's own word
    for how the opening went, one of a function that says it answers yes
    or no (-> bool), and one kept under a name of its own that nothing
    reads before the look's check. Any other call before the check keeps
    something a page may have said, a title put in the file say, so it is
    left to run as it is on the tab, where whatever it asks of a tab the
    app does not read is caught as a read (review of #453)."""
    found = {}
    for fn in looks(tree):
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
            after = [line for line in asked
                     if value.lineno < line and _same_look(fn, value.lineno, line)]
            if not after or not _keeps_nothing_of_the_page(fn, n, min(after), answers):
                continue
            state = isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "state"
            found[value.func.attr] = found.get(value.func.attr, False) or state
    return found


def _keeps_nothing_of_the_page(fn, stmt, check: int, answers: dict) -> bool:
    if isinstance(stmt, ast.Expr):
        return True
    if answers.get(stmt.value.func.attr) == {"bool"}:
        return True
    target = stmt.targets[0]
    if len(stmt.targets) != 1 or not isinstance(target, ast.Name):
        return False
    if target.id == "state":
        return True
    return not any(isinstance(x, ast.Name) and x.id == target.id and isinstance(x.ctx, ast.Load)
                   and stmt.end_lineno < x.lineno < check for x in ast.walk(fn))


def opened_before_the_look(app: Path) -> dict:
    return stood_in_before_the_check(tree_of(app), answers_of(app))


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


def diagnosed(app: Path, tab, tmp_path, monkeypatch, capsys, landed=None):
    """The app's own Diagnose, through main(), with a made-up config, no
    browser and `tab` for every tab it asks for. Hands back the app's
    module, the exit code, what was said and which stand-ins were reached.
    `landed` is told the site module and the name of each as it is reached."""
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
            if landed is not None:
                landed(site, _name)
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
    return mod, code, said, opened


# Said only of a tab that was read: that there is a picture beside the
# file, and what was counted on the page (review of #453).
ONLY_OF_A_TAB_THAT_WAS_READ = ("The screenshot beside it", "Purchase history:",
                               "Print-receipt controls found", "is on its home page",
                               "Left out:")


@pytest.mark.parametrize("app", LOOKED, ids=lambda d: d.name)
def test_a_diagnose_of_a_tab_at_another_address_reads_nothing_of_it(
        app, tmp_path, monkeypatch, capsys):
    tab = Elsewhere()
    _mod, code, said, opened = diagnosed(app, tab, tmp_path, monkeypatch, capsys)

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
    for words in ONLY_OF_A_TAB_THAT_WAS_READ:
        assert words not in said, "%s says %r of a tab it did not read" % (app.name, words)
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


# -- what answers for a call made before the check -----------------------------------

LOOK = """
class App:
    def cmd_diagnose(self):
        page = self.page()
        tab = tabs.TabReads(page, site.is_safe_url)
        info = {}
        try:
%s
            tab.sure()
            info["rows"] = site.rows(page)
        except tabs.TabNotRead:
            pass
        tab.keep(info)
        write_shaped(out, info, words)
"""
ANSWERS = {"goto_documents": {"bool"}, "goto_orders": {"Optional[dict]"}, "page_title": {"str"},
           "open_list": {"str"}, "set_private_words": {"None"}}


def stood_in(*before) -> dict:
    lines = "\n".join("            " + line for line in before)
    return stood_in_before_the_check(ast.parse(LOOK % lines), ANSWERS)


def test_a_call_that_opens_the_page_is_answered_for():
    assert stood_in("site.goto_documents(page)") == {"goto_documents": False}
    assert stood_in("found = site.goto_documents(page)",
                    "info['documents_page_found'] = found") == {"goto_documents": False}
    assert stood_in("info['documents_page_found'] = site.goto_documents(page)") == {
        "goto_documents": False}
    assert stood_in("state = site.open_list(page)", "if state != site.READY:",
                    "    return") == {"open_list": True}
    # The page's own request for its list, kept for the read after the check.
    assert stood_in("request = site.goto_orders(page)") == {"goto_orders": False}


def test_a_call_that_keeps_what_a_page_said_before_the_check_is_run_as_a_read():
    """The reviewer's example: a title put in the file above the check. It
    is not answered for, so it runs on the tab and is caught there."""
    assert stood_in("info['title'] = site.page_title(page)") == {}
    assert stood_in("title = site.page_title(page)", "info['title'] = title") == {}
    assert stood_in("request = site.goto_orders(page)", "info['asked'] = request") == {}
    assert stood_in("site.goto_documents(page)",
                    "info['title'] = site.page_title(page)") == {"goto_documents": False}


def test_a_call_after_the_check_is_never_answered_for():
    assert "rows" not in stood_in("site.goto_documents(page)")


def test_every_call_answered_for_today_is_still_found():
    """Seventy-seven apps open their page before the check, so a rule that
    answered for none is not mistaken for one that passed."""
    opening = [d.name for d in APPS if opened_before_the_look(d)]
    assert len(opening) >= 77, opening


# -- from a blank tab of the run's own ------------------------------------------------

class Blank(Elsewhere):
    """A new tab of the run's own, still blank, in a browser that is signed
    in to the provider. Nothing is asked of it either: what would load the
    provider's page in it is stood in for, and puts it there."""
    url = "about:blank"


@functools.lru_cache(maxsize=None)
def _calls_of(app: Path) -> dict:
    """For each function of the app's own modules, by name: whether it
    loads a page by its address (goto), and the names it calls."""
    found = {}
    for tree in own_modules(app):
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            loads, called = found.setdefault(fn.name, [False, set()])
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, (ast.Name, ast.Attribute)):
                    name = n.func.id if isinstance(n.func, ast.Name) else n.func.attr
                    called.add(name)
                    if name == "goto" and isinstance(n.func, ast.Attribute):
                        found[fn.name][0] = True
    return found


def can_load_a_page(app: Path, name: str) -> bool:
    """Whether the app's function of this name loads a page by its address,
    itself or through a function of the app's that it calls. By name, so a
    method counts for any object: more is found than is so, never less,
    but for a page loaded some way other than goto."""
    known, seen, todo = _calls_of(app), set(), [name]
    while todo:
        here = todo.pop()
        if here in seen or here not in known:
            continue
        seen.add(here)
        if known[here][0]:
            return True
        todo.extend(known[here][1])
    return False


def site_calls_of_the_looks(app: Path) -> set:
    return {n.func.attr for fn in looks(tree_of(app)) for n in ast.walk(fn)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and ast.unparse(n.func.value) == "site"}


def an_address_it_reads(site, check) -> str:
    """An address of the provider's that the app reads, from its own site
    module, for the tab to have landed on."""
    def texts(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for v in value.values():
                yield from texts(v)
        elif isinstance(value, (list, tuple)):
            for v in value:
                yield from texts(v)
    for name in sorted(vars(site)):
        if name.startswith("__"):
            continue
        for text in texts(getattr(site, name)):
            if text.startswith("https://") and " " not in text and check(text):
                return text
    raise AssertionError("no address of its own is among the site module's")


# The apps whose Diagnose never took a blank tab of the run's own to the
# provider, before the check was asked (#453) or since. From such a tab
# they read nothing then, a blank page, and are told so now. Each is here
# on purpose and for the reason beside it, and the case below holds both
# lists to what they say.
#
# These read the tab the person left open and load no page themselves.
# Nothing a look of theirs calls in the site module loads a page by its
# address, which the case below checks from the source. Some have a way
# to the documents that presses the portal's own links from a signed-in
# page (American Express, Marin Water, NW Natural, Wells Fargo), which a
# blank tab has none of.
READS_THE_TAB_LEFT_OPEN = {
    "affirm", "amazonvisa", "amex", "aok", "bbva", "bofa", "cibc", "cloudflare", "comdirect",
    "consorsbank", "direkt1822", "dkb", "expressscripts", "fidelity", "fidelitydirect", "hanseatic",
    "huntington",
    "invest529", "marinwater", "mbna", "mercury", "mtb", "municipalonlinepayments", "mypay",
    "norisbank", "nwnatural",
    "officedepot", "progressive", "raisin", "renaultbank", "republicservices",
    "rocketmortgage", "samsclub", "santander", "santanderus", "sonic", "strike", "traderepublic",
    "treasurydirect", "tsp", "ubiquiti", "welcomelink", "wellsfargo",
}
# These can load a page, and never did in a tab that was not on the
# provider's site already. Each was read through from Diagnose down.
LOADS_ONLY_A_TAB_ON_ITS_SITE = {
    "aliexpress": "the list is asked for only once account_tag has named a member, which it "
                  "does only for a tab on AliExpress's own pages",
    "anthem": "collect_documents hands back nothing for a tab that is not on Anthem",
    "bwbank": "_folder stops as signed out at a tab that is not on the bank's site",
    "ing": "Diagnose reads only the list on screen (navigate=False) and moves no tab",
    "kaiser": "the bills are read only in a tab already on My Documents (_require_history_frame)",
    "netbenefits": "make_statement and read_plan_choices ask only a tab already on a signed-in "
                   "workplaceservices page",
    "oneandone": "collect_documents stops as signed out at a tab that is not on 1&1's site",
    "ottonova": "its page() opens the sign-in page in a blank tab of the run's own before "
                "Diagnose is handed it, which no stand-in for page() does here",
    "scalable": "Diagnose lists with none_off_the_mailbox, which finds nothing off the mailbox",
    "simplisafe": "the list is asked for only when the tab is on SimpliSafe's site already",
    "sparkassepc": "_folder stops as signed out at a tab that is not on the bank's site",
    "starlink": "the list is asked for only when the tab is on Starlink's site already",
}
NEVER_OPENED_FROM_A_BLANK_TAB = READS_THE_TAB_LEFT_OPEN | set(LOADS_ONLY_A_TAB_ON_ITS_SITE)


def test_the_apps_left_out_of_the_blank_tab_case_are_apps():
    assert NEVER_OPENED_FROM_A_BLANK_TAB <= {d.name for d in APPS}
    assert not READS_THE_TAB_LEFT_OPEN & set(LOADS_ONLY_A_TAB_ON_ITS_SITE)
    # More than half of the apps are held to it.
    assert len(APPS) - len(NEVER_OPENED_FROM_A_BLANK_TAB) >= 76


@pytest.mark.parametrize("app", LOOKED, ids=lambda d: d.name)
def test_a_diagnose_from_a_blank_tab_of_the_runs_own_reads_the_providers_page(
        app, tmp_path, monkeypatch, capsys):
    """What United and CHECK24 lost when the check was first asked (review
    of #453): the look asked before anything had opened the provider's
    page, and the call that used to open it came after."""
    from paperpull_core import tabs
    tab = Blank()
    monkeypatch.setattr(tabs, "is_own", lambda asked: asked is tab)
    left_out = app.name in NEVER_OPENED_FROM_A_BLANK_TAB

    def landed(site, name):
        # Only a call that can load a page takes the tab anywhere, and it
        # lands on a page of the provider's, the browser being signed in.
        if can_load_a_page(app, name):
            check = getattr(site, check_of(app))
            assert not check(Blank.url)
            tab.url = an_address_it_reads(site, check)

    first = []     # each look, and what its first check answered
    real = tabs.TabReads.sure

    def sure(self, page=None):
        if not any(self is look for look, _answer in first):
            first.append((self, self.on_site(page)))
            # Taken away once the check has answered, so the rest of the
            # run is the one the case above holds, where nothing is asked.
            tab.url = AWAY
        return real(self, page)
    monkeypatch.setattr(tabs.TabReads, "sure", sure)

    _mod, _code, said, _opened = diagnosed(app, tab, tmp_path, monkeypatch, capsys,
                                           landed=None if left_out else landed)

    assert tab.asked == [], "%s asked %s of the tab. %s" % (app.name, tab.asked, said[-600:])
    assert first, "%s's Diagnose never asked whether its tab may be read" % app.name
    answers = [answer for _look, answer in first]
    if app.name in READS_THE_TAB_LEFT_OPEN:
        loading = sorted(name for name in site_calls_of_the_looks(app)
                         if can_load_a_page(app, name))
        assert not loading, ("%s's Diagnose can load a page (%s), so it is no longer one that "
                             "only reads the tab left open" % (app.name, ", ".join(loading)))
    if left_out:
        assert not any(answers), ("%s's Diagnose reads from a blank tab now, so it comes off "
                                  "the list of those that never did" % app.name)
        return
    assert all(answers), (
        "%s's Diagnose asks whether its tab may be read while the tab is still blank, so a "
        "signed-in Diagnose from a tab of the run's own reads nothing. Open the provider's "
        "page before the check. %s" % (app.name, said[-600:]))
