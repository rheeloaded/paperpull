"""No app takes the first of several of the person's tabs by hand (#272).

Every document app picked the tab it works in the same way, the first of
the person's tabs on the provider's site, or a new tab of its own. On
PaperPull Server the browser brings back the tabs of its last session when
it starts, so that first tab was an old one whose session had ended,
showing the sign-in, and each Open sign-in window opened another tab after
it. The person signed in in the newest, and Ally read the oldest and said
it had signed them out, every time.

So every app hands its own list of the person's tabs to tabs.pick, which
takes one that does not look signed out, then the newest. Two questions are
put to every app.

  * By its source. No method of the app takes the first or last of a list
    of tabs ([0], [-1], next(iter(...)), next(tab for tab in ...)) on its
    attached-browser path. The
    browser a run launches itself is a profile of the app's own with the one
    window it opened (LAUNCHED), so `ctx.pages[0] if ctx.pages else
    ctx.new_page()` is left as it is. An app that has to keep a pick of its
    own is in ALLOWED with its reason and the test that holds its pick.
  * By running it. Each tab picker, on the stand-in browser of
    test_no_app_acts_on_another_sites_tab.py, is given two of the person's
    tabs on the provider's site with nothing on them to tell them apart. It
    hands over the newer, and with that one closed it hands over the older.
    It loads, presses and closes neither. An app that only ever works in
    tabs of its own is named in OWN_TABS_ONLY, so a pass says what it
    checked.
"""
import ast
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_no_app_acts_on_another_sites_tab as standin  # noqa: E402
from test_no_app_acts_on_another_sites_tab import (  # noqa: E402
    APPS, REPO, Tab, built, entry_of, forget_tabs, own_addresses, picked, tab_pickers)

# The apps that keep a pick of their own, each with its reason and the test
# that holds its pick.
STACKED = ("moved when the branches are stacked. Another fix of 2026-11-29 is "
           "changing this app on its own branch at the same time")
STACKED_TEST = "core/tests/test_no_app_acts_on_another_sites_tab.py"
# app: (reason, the test that holds its pick, the methods allowed, or None
# for the whole app, which is then not run below either).
ALLOWED = {
    "bofa": (STACKED, STACKED_TEST, None),
    "coinbase": (STACKED, STACKED_TEST, None),
    "ing": (STACKED, STACKED_TEST, None),
    "treasurydirect": (STACKED, STACKED_TEST, None),
    "tualatin": (STACKED, STACKED_TEST, None),
    "ziply": (STACKED, STACKED_TEST, None),
    "kaiser": ("Kaiser refuses two document lists for one account, so the one left is "
               "taken by its place, and it waits on its bill tab by its place, which "
               "picks nothing. Its pick of a signed-out tab and its last pick are tabs.pick",
               "apps/kaiser/tests/test_a_run_takes_the_tab_signed_in.py::"
               "test_a_dead_sign_in_tab_first_is_passed_over_for_the_newer_signed_in_one",
               {"_wait_for_bill_tab"}),
}

# The apps whose every tab picker opens a tab of the run's own and never
# takes one of the person's, so the run below has nothing of theirs to
# hand them and says so.
OWN_TABS_ONLY = {"amazon", "bestbuy", "costco", "ebay", "gap", "github", "homedepot", "kroger",
                 "lowes", "meijer", "robinhood", "usaa", "walmart", "wealthfront"}

# What is done to a tab that changes it, which choosing a tab never does.
CHANGES = {"goto", "close", "click", "dblclick", "reload", "bring_to_front", "press",
           "fill", "check", "tap", "go_back", "go_forward", "set_content"}


def _mentions(node, names) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Attribute) and n.attr == "pages":
            return True
        if isinstance(n, ast.Name) and n.id in names:
            return True
    return False


def _first_or_last(node) -> bool:
    s = node.slice
    if isinstance(s, ast.Constant) and s.value == 0:
        return True
    return isinstance(s, ast.UnaryOp) and isinstance(s.op, ast.USub) \
        and isinstance(s.operand, ast.Constant) and s.operand.value == 1


def _launched(ifexp) -> bool:
    """`ctx.pages[0] if ctx.pages else ctx.new_page()`, the browser the run
    launched itself, a profile of the app's own."""
    return isinstance(ifexp, ast.IfExp) and isinstance(ifexp.body, ast.Subscript) \
        and isinstance(ifexp.body.value, ast.Attribute) and ifexp.body.value.attr == "pages" \
        and isinstance(ifexp.test, ast.Attribute) and ifexp.test.attr == "pages" \
        and isinstance(ifexp.orelse, ast.Call) and isinstance(ifexp.orelse.func, ast.Attribute) \
        and ifexp.orelse.func.attr == "new_page"


def _attached_test(node) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "_cdp_mode" \
        and isinstance(node.value, ast.Name) and node.value.id == "self"


def _launched_only(fn) -> set:
    """The ids of every node reached only when the run launched its own
    browser, the else of `if self._cdp_mode` and whatever follows an
    `if self._cdp_mode:` that always returns."""
    out = set()

    def mark(stmts):
        for s in stmts:
            out.update(id(n) for n in ast.walk(s))

    for n in ast.walk(fn):
        for field in ("body", "orelse", "finalbody"):
            stmts = getattr(n, field, None)
            if not isinstance(stmts, list):
                continue
            for i, s in enumerate(stmts):
                if isinstance(s, ast.If) and _attached_test(s.test):
                    mark(s.orelse)
                    if s.body and isinstance(s.body[-1], (ast.Return, ast.Raise)):
                        mark(stmts[i + 1:])
    return out


def hand_picks(path: Path) -> list:
    """Every place in the file that takes the first or last of a list of
    tabs, as (function, line)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        names = set()
        for n in sorted((n for n in ast.walk(fn) if isinstance(n, ast.Assign)),
                        key=lambda n: (n.lineno, n.col_offset)):
            if _mentions(n.value, names):
                names.update(t.id for t in n.targets if isinstance(t, ast.Name))
        launched = {id(n.body) for n in ast.walk(fn) if _launched(n)} | _launched_only(fn)
        for n in ast.walk(fn):
            if isinstance(n, ast.Subscript) and _first_or_last(n) and id(n) not in launched:
                inner = n.value.value if isinstance(n.value, ast.Subscript) else n.value
                if _mentions(inner, names):
                    found.append((fn.name, n.lineno))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "next" \
                    and n.args and isinstance(n.args[0], ast.Call) \
                    and isinstance(n.args[0].func, ast.Name) and n.args[0].func.id == "iter" \
                    and _mentions(n.args[0], names):
                found.append((fn.name, n.lineno))
            # next(tab for tab in <tabs> if ...), the first tab that matches.
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "next" \
                    and n.args and isinstance(n.args[0], ast.GeneratorExp):
                gen = n.args[0]
                bound = {t.id for c in gen.generators for t in ast.walk(c.target)
                         if isinstance(t, ast.Name)}
                if isinstance(gen.elt, ast.Name) and gen.elt.id in bound \
                        and any(_mentions(c.iter, names) for c in gen.generators):
                    found.append((fn.name, n.lineno))
    return sorted(set(found))


def _not_allowed(app, picks):
    if app.name not in ALLOWED:
        return picks
    methods = ALLOWED[app.name][2]
    return [] if methods is None else [p for p in picks if p[0] not in methods]


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_no_app_takes_the_first_of_several_tabs_by_hand(app):
    picks = _not_allowed(app, hand_picks(entry_of(app)))
    assert not picks, (
        "%s takes the first or last of a list of tabs by hand at %s. Hand the list to "
        "tabs.pick, or name the app in ALLOWED with its reason and the test that "
        "holds its pick" % (app.name, picks))


def test_every_app_allowed_still_exists_still_picks_by_hand_and_names_its_test():
    names = {app.name: app for app in APPS}
    for name, (reason, held_by, methods) in sorted(ALLOWED.items()):
        assert name in names, "%s is allowed but is no longer an app" % name
        assert reason.strip(), "%s is allowed without a reason" % name
        picks = hand_picks(entry_of(names[name]))
        assert picks, (
            "%s is allowed a pick of its own but no longer has one. Take it off ALLOWED" % name)
        for method in methods or ():
            assert method in {p[0] for p in picks}, (
                "%s.%s is allowed a pick of its own but no longer has one" % (name, method))
        path, _, test = held_by.partition("::")
        assert (REPO / path).exists(), "%s names %s, which is not there" % (name, path)
        if test:
            assert "def %s(" % test in (REPO / path).read_text(encoding="utf-8")


def test_the_census_finds_the_pick_it_is_about(tmp_path):
    """The rule above finds the pick #272 was about, and not the launched
    browser's own window."""
    sample = tmp_path / "sample_docs.py"
    sample.write_text(
        "class App:\n"
        "    def page(self):\n"
        "        ctx = self.browser()\n"
        "        if self._cdp_mode:\n"
        "            live = [p for p in ctx.pages if not p.is_closed()]\n"
        "            dom = [p for p in live if site.is_safe_url(p.url or '')]\n"
        "            self._work_page = dom[0] if dom else tabs.new_tab(ctx)\n"
        "        else:\n"
        "            self._work_page = ctx.pages[0] if ctx.pages else ctx.new_page()\n"
        "    def other(self, ctx):\n"
        "        mine = [p for p in ctx.pages]\n"
        "        return next(iter(mine), None) or (mine or [None])[-1]\n"
        "    def expired(self, ctx):\n"
        "        mine = [p for p in ctx.pages]\n"
        "        gone = next((p for p in mine if site.looks_signed_out(p)), None)\n"
        "        return next((p.url for p in mine), None) or gone\n",
        encoding="utf-8")
    assert hand_picks(sample) == [("expired", 15), ("other", 12), ("page", 7)]


# -- by running each app -----------------------------------------------------------

@pytest.fixture
def no_debugging_list(monkeypatch):
    """The stand-in browser has no debugging address, so the browser's own
    order of its tabs cannot be read and the order the attach gave is
    kept, oldest first as the tabs were put there."""
    from paperpull_core import browser

    def refused(*_a, **_kw):
        raise OSError("no debugging address here")

    monkeypatch.setattr(browser, "open_local", refused)


def _changed(tab):
    return [act for act in tab._state["acts"] if act[0] in CHANGES] + tab._state["loads"]


def _asked(inst, name):
    try:
        return getattr(inst, name)()
    except (standin.Enough, standin.Blank):
        return None


@pytest.mark.parametrize("app", APPS, ids=lambda d: d.name)
def test_of_two_of_the_persons_tabs_the_newer_is_handed_over(app, tmp_path, monkeypatch,
                                                            no_debugging_list):
    """At the first address on the site the picker takes a tab of the
    person's at. An app may refuse two tabs at one address, as Mercury
    refuses two Statements tabs, and the next address is tried then."""
    if app.name in ALLOWED and ALLOWED[app.name][2] is None:
        pytest.skip("allowed, %s" % ALLOWED[app.name][0])
    mod, site, _storage, inst, context = built(app, tmp_path, monkeypatch)
    names, attrs = tab_pickers(mod)
    checked = []
    for name in names:
        refused = []
        for home in own_addresses(site):
            alone = Tab(home, context, site.is_safe_url)
            if picked(inst, name, context, [alone], attrs) is not alone:
                continue
            older = Tab(home, context, site.is_safe_url)
            newer = Tab(home, context, site.is_safe_url)
            context.pages[:] = [older, newer]
            forget_tabs(inst, attrs)
            try:
                got = _asked(inst, name)
            except SystemExit as stop:
                refused.append((home, str(stop.code)))
                continue
            assert got is newer, "%s.%s() did not hand over the newer of two tabs of the person's" % (
                app.name, name)
            newer._state["closed"] = True
            again = _asked(inst, name)
            assert again is older, (
                "%s.%s(), asked again with the newer tab closed, did not hand over the older" % (
                    app.name, name))
            for tab in (older, newer):
                assert not _changed(tab), "%s.%s() changed a tab while choosing it, %s" % (
                    app.name, name, _changed(tab))
            checked.append(name)
            break
        else:
            assert not refused, "%s.%s() refused two tabs at every address, %s" % (
                app.name, name, refused)
    if app.name in OWN_TABS_ONLY:
        assert not checked, (
            "%s is said to work only in tabs of its own, but %s took a tab of the person's. "
            "Take it off OWN_TABS_ONLY" % (app.name, checked))
        pytest.skip("%s works only in tabs of its own, so it has none of the person's to "
                    "choose among" % app.name)
    assert checked, (
        "%s took no tab of the person's at any address on its site, so this checked "
        "nothing. If it only ever works in tabs of its own, name it in OWN_TABS_ONLY" % app.name)


def test_a_preference_of_an_apps_own_is_kept(tmp_path, monkeypatch, no_debugging_list):
    """American Express banking takes a tab on its documents page before any
    other Amex tab, even an older one."""
    app = REPO / "apps" / "amexbanking"
    mod, site, _storage, inst, context = built(app, tmp_path, monkeypatch)
    home = own_addresses(site)[0]
    documents = home.rstrip("/") + "/documents-invented"
    monkeypatch.setattr(site, "on_documents_page", lambda tab: tab.url == documents)
    on_documents = Tab(documents, context, site.is_safe_url)
    plain = Tab(home, context, site.is_safe_url)
    context.pages[:] = [on_documents, plain]
    assert site.is_safe_url(documents)
    assert inst.page() is on_documents
