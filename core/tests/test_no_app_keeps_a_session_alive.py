"""No app presses a button that keeps a provider's session going.

A provider that has seen nobody for a while asks whether to keep the
session, and nine apps pressed its "Continue session" or "I'm still here"
themselves. That answers a dialog at the provider in the person's name,
which PaperPull never does. Schwab stopped in #411 and the other eight in
#474, and paperpull_core.session_prompt is now the one place that looks
for such a button. It presses nothing and stops the run.

So this asks four things.

  * No pattern, plain text or selector text that reaches a locator, in an
    app or the core, picks such a button, followed back to where it is
    built (test_every_app_hands_playwright_a_pattern_it_can_read). Only
    session_prompt's own does.
  * No app or core module has such a button's words in a string it runs
    on, as a pattern, a selector, a script or an allowlist a press is
    checked against, whatever way it is pressed.
  * session_prompt itself presses nothing.
  * Each of the nine still asks it.
"""
import ast
import importlib.util
import re
import sys
from pathlib import Path

import pytest

from paperpull_core import run_reporting, session_prompt

REPO = Path(__file__).resolve().parents[2]


def _beside(name, file):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


dismiss = _beside("_dismiss_census", "test_no_dismiss_press_picks_a_leaving_control.py")

THE_ONE_PLACE = "core/paperpull_core/session_prompt.py"
STOPS_AT_ITS_PROMPT = ("ally", "capitalone", "chase", "discoverbank", "discovercard",
                       "navyfederal", "schwab", "usbank", "vanguard")

# What such a button says.
LABELS = ["Continue session", "Continue my session", "Yes, continue session", "I'm still here",
          "Stay signed in", "Stay logged in", "Keep me signed in", "Keep me logged in",
          "Extend session", "Extend my session", "Still there?", "Still here?"]


# -- by the locator it reaches -------------------------------------------------

def _picked_by(rx) -> list:
    return [label for label in LABELS if rx.search(label)]


def picks():
    """(where, what) for everything handed to a locator that picks one."""
    out = []
    for where, _reaches, text, flags in dismiss.written_patterns():
        try:
            rx = re.compile(text, flags)
        except re.error:
            continue
        if _picked_by(rx):
            out.append((where, text))
    for where, _reaches, text, exact in dismiss.plain_texts():
        words = " ".join(text.split()).lower()
        if words and any(words == l.lower() if exact else words in l.lower() for l in LABELS):
            out.append((where, text))
    for where, text in dismiss.css_texts():
        if text and any(text.lower() in l.lower() for l in LABELS):
            out.append((where, text))
    return out


def test_no_locator_picks_a_button_that_keeps_a_session_going():
    found = ["%s, %r" % (where, text) for where, text in picks()
             if not where.startswith(THE_ONE_PLACE)]
    assert not found, ("These find a button that keeps a session going. Stop the run with "
                       "session_prompt.stop_if_shown instead. %s" % "; ".join(found))


def test_the_locators_are_really_read():
    """Not vacuous. The one place that does look for the button is seen."""
    assert [where for where, _ in picks() if where.startswith(THE_ONE_PLACE)]


# -- by the words, however the press is made -----------------------------------

# A pattern's own syntax between words, read as the space it stands for.
_BETWEEN = re.compile(r"\\[sWb][+*?]?|\(\?[!=:]|\[[^\]\w]*\][+*?]?|[\s_-]+")
_WORDS = re.compile(
    r"(?:continue|extend|renew|keep)\W{0,3}(?:(?:my|your|this|the)\W{1,4})*session|"
    r"\bi\W{0,4}m still here|still \(?(?:there|here)[^\"']{0,8}\?|\bstill here\b|"
    r"\b(?:stay|keep me|remain)\W{1,3}(?:signed|logged)|keep ?alive(?! ?\|)", re.I)


def words_of_one(source: str) -> list:
    """(line, the module name it is bound to or "", string) for each string
    this source runs on, so no docstring, that has the words of such a
    button in it."""
    tree = ast.parse(source)
    said = {id(n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    bound = {id(n): stmt.targets[0].id for stmt in tree.body
             if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Name)
             for n in ast.walk(stmt)}
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in said \
                and _WORDS.search(_BETWEEN.sub(" ", node.value)):
            out.append((node.lineno, bound.get(id(node), ""), node.value[:80]))
    return out


# Strings with such words that press nothing, by file and the name they are
# bound to, with the reason.
REFUSES = {
    ("apps/chasebusiness/chasebusiness_site.py", "FORBIDDEN_CONTROL_RE"):
        "the blocklist, which refuses such a button",
    ("apps/chasebusiness/chasebusiness_site.py", "ACCOUNT_ACTION_RE"):
        "the words an account menu entry must never carry",
    ("apps/firsthorizon/firsthorizon_site.py", "FORBIDDEN_CONTROL_RE"):
        "the blocklist, which refuses such a button",
}


def modules():
    return sorted(list(REPO.glob("apps/*/*.py")) + list(REPO.glob("core/paperpull_core/*.py")))


def test_no_module_holds_the_words_of_a_button_that_keeps_a_session_going():
    found, refuses = [], set()
    for path in modules():
        name = path.relative_to(REPO).as_posix()
        if name == THE_ONE_PLACE:
            continue
        for line, bound, text in words_of_one(path.read_text(encoding="utf-8-sig")):
            if (name, bound) in REFUSES:
                refuses.add((name, bound))
            else:
                found.append("%s line %d, %r" % (name, line, text))
    assert not found, ("These name a button that keeps a session going, which no app presses. "
                       "%s" % "; ".join(found))
    assert refuses == set(REFUSES), "no longer there, so take it off the list"


# Each way the nine wrote it, and others an app could.
PRESSED = {
    "a loop of patterns": '''
def dismiss_timeout(page):
    for pattern in (r"i'?m still here", r"stay (signed|logged) in"):
        page.get_by_role("button", name=re.compile(pattern, re.I)).first.click()
''',
    "one pattern": '''
def dismiss(page):
    page.get_by_role("button", name=re.compile(r"continue session", re.I)).first.click()
''',
    "a pattern spelled out": '''
KEEP_RE = re.compile(r"^\\s*(stay\\s+(signed|logged)\\s+in|continue\\s+session)\\s*$", re.I)
def dismiss(page):
    for b in page.locator("button").all():
        if KEEP_RE.search(b.inner_text()):
            b.click()
''',
    "a selector": '''
def dismiss(page):
    page.locator("button:has-text('Extend my session')").click()
''',
    "an id": '''
def dismiss(page):
    page.click("#keep-alive")
''',
    "page script": '''
def dismiss(page):
    page.evaluate("() => [...document.querySelectorAll('button')]"
                  ".find(b => /still there\\\\?/i.test(b.textContent)).click()")
''',
    "an allowlist": '''
SAFE_DOC_CONTROL_RE = re.compile(r"(download|still\\s+here|continue\\s+session)", re.I)
''',
}


@pytest.mark.parametrize("how", sorted(PRESSED))
def test_each_way_of_writing_the_press_is_found(how):
    assert words_of_one(PRESSED[how])


def test_words_that_name_no_such_button_are_let_be():
    assert words_of_one('''
def read(page):
    """Never presses Continue session."""
    log.info("the file is still there")
    page.get_by_role("button", name="Continue")
    return "your session has expired"
''') == []


# -- the one place that looks --------------------------------------------------

def test_the_one_place_that_looks_presses_nothing():
    tree = ast.parse((REPO / THE_ONE_PLACE).read_text(encoding="utf-8"))
    called = {n.func.attr for n in ast.walk(tree)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert called <= {"compile", "get_by_role", "nth", "count", "is_visible", "__init__"}, called


@pytest.mark.parametrize("app", STOPS_AT_ITS_PROMPT)
def test_each_app_whose_prompt_is_known_stops_at_it(app):
    tree = ast.parse((REPO / "apps" / app / ("%s_site.py" % app)).read_text(encoding="utf-8-sig"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    assert [c for c in calls if ast.unparse(c.func) == "session_prompt.stop_if_shown"]
    assert len([c for c in calls if ast.unparse(c.func) == "_stop_for_session_prompt"]) >= 2


# -- what it does --------------------------------------------------------------

class _Button:
    def __init__(self, visible):
        self.visible = visible

    def is_visible(self):
        return self.visible


class _Page:
    """Buttons as (name, whether it shows). It has no way to press one."""

    def __init__(self, *buttons):
        self.buttons = buttons

    def get_by_role(self, role, name):
        assert role == "button"
        found = [_Button(shows) for label, shows in self.buttons if name.search(label)]

        class Found:
            count = staticmethod(lambda: len(found))
            nth = staticmethod(found.__getitem__)
        return Found


@pytest.mark.parametrize("label", LABELS + ["I’m still here"])
def test_a_prompt_that_shows_stops_the_run(label):
    with pytest.raises(session_prompt.StillThere):
        session_prompt.stop_if_shown(_Page((label, True)), "Testco")


def test_a_hidden_copy_ahead_of_the_prompt_does_not_hide_it():
    assert session_prompt.is_shown(_Page(("Stay signed in", False), ("Stay signed in", True)))


@pytest.mark.parametrize("page", [
    _Page(), _Page(("Continue session", False)), _Page(("Continue", True), ("Sign out", True)), object(),
], ids=["no button", "hidden", "other buttons", "a page that cannot be read"])
def test_anything_else_does_not(page):
    assert session_prompt.stop_if_shown(page, "Testco") is None


@pytest.mark.parametrize("panel, button", [(False, "Resume"), (True, "Continue")])
def test_it_says_what_to_do_in_the_words_of_where_the_run_is(monkeypatch, capsys, panel, button):
    monkeypatch.delenv(run_reporting.MARK_ENV, raising=False)
    if panel:
        monkeypatch.setenv(run_reporting.MARK_ENV, "a" * 32)
    with pytest.raises(session_prompt.StillThere):
        session_prompt.stop_if_shown(_Page(("Continue session", True)), "Testco")
    said = capsys.readouterr().out
    assert "Testco is asking whether you are still there" in said
    assert "sign in again" in said
    assert "%s then picks up where it stopped" % button in said


@pytest.mark.parametrize("during", [None, RuntimeError("a press that failed")])
def test_the_panel_is_told_the_provider_needed_the_person(during):
    """And no `except Exception` on the way out takes the stop."""
    why = []
    with pytest.raises(SystemExit) as stopped:
        try:
            try:
                if during:
                    raise during
                session_prompt.stop_if_shown(_Page(("Continue session", True)), "Testco")
            except Exception:
                session_prompt.stop_if_shown(_Page(("Continue session", True)), "Testco")
        finally:
            why.append(run_reporting.stop_reason())
    assert why == ["needs_you"]
    assert stopped.value.code == 1
