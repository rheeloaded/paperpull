"""Every app opens its sign-in page through the core's redirect guard.

A plain page.goto follows a redirect before anything has read where it
leads, so a check of the tab's address afterwards comes too late, the
other site has been visited (#332). paperpull_core.redirects.open_sign_in
checks each step of the load before it is asked. This holds every app to it
in the two places Login opens a page for a person to sign in at.

* cmd_login never calls goto itself. A shop's app that starts its own
  browser opened the shop's page there.
* What cmd_login calls on a tab the run opened, under its tabs.is_own test,
  opens the page through the guard, and so does every function named
  open_sign_in.

And no file of an app hands goto its URLS["login"]. A page of documents
that Login or a run opens is not a sign-in page and is not held here, even
where a signed-out session would be sent on from it to one.

The apps are read, not run, apart from the shops' own Login, which is run
against a stand-in for a tab.
"""
import ast
import importlib
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

REPO = Path(__file__).resolve().parents[2]
APPS = sorted(d for d in (REPO / "apps").iterdir() if (d / ("%s_site.py" % d.name)).exists())
SHOPS = sorted(p for p in (REPO / "apps").glob("*/*_receipts.py")
               if "redirects.open_sign_in(" in p.read_text(encoding="utf-8-sig"))

# The guards an app may hand over, its own allowlist or, where the sign-in is
# on a host the app reads nothing from, that and the sign-in's hosts.
GUARDS = {"is_safe_url", "is_sign_in_load"}

# Opened through a guard of the app's own, and why.
OWN_GUARD = {("check24", "open_activities"):
             "check24_site._Guard holds every load of the tab for as long as it is open, "
             "and lets only the list of activities and a contract through"}


def _calls(node):
    return [c for c in ast.walk(node) if isinstance(c, ast.Call)]


def _last(node) -> str:
    return ast.unparse(node).rsplit(".", 1)[-1]


def _gotos(node):
    return [c for c in _calls(node) if isinstance(c.func, ast.Attribute) and c.func.attr == "goto"]


def _guarded(fn) -> bool:
    """It opens a page through the core, with a guard of the app's, and in no
    other way."""
    opens = [c for c in _calls(fn) if ast.unparse(c.func) == "redirects.open_sign_in"]
    return bool(opens) and not _gotos(fn) and all(
        len(c.args) == 3 and not c.keywords and _last(c.args[2]) in GUARDS for c in opens)


def _own_tab_openers(login):
    """The site functions cmd_login calls on a tab the run opened itself."""
    for node in ast.walk(login):
        if isinstance(node, ast.If) and any(
                ast.unparse(c.func) == "tabs.is_own" for c in _calls(node.test)):
            for part in node.body:
                for call in _calls(part):
                    if ast.unparse(call.func).startswith("site."):
                        yield call.func.attr


def _wrong(slug, site_text, entry_text) -> list:
    site, entry = ast.parse(site_text), ast.parse(entry_text)
    functions = {f.name: f for f in ast.walk(site) if isinstance(f, ast.FunctionDef)}
    wrong, openers = [], {n for n in functions if n == "open_sign_in"}
    for login in ast.walk(entry):
        if isinstance(login, ast.FunctionDef) and login.name == "cmd_login":
            wrong += ["cmd_login calls goto on line %d" % c.lineno for c in _gotos(login)]
            openers |= set(_own_tab_openers(login))
            if any(ast.unparse(c.func) == "redirects.open_sign_in" for c in _calls(login)) \
                    and not _guarded(login):
                wrong.append("cmd_login opens the page without the app's guard")
    for name in sorted(openers):
        if (slug, name) not in OWN_GUARD and not (
                name in functions and _guarded(functions[name])):
            wrong.append("%s does not open its page through redirects.open_sign_in" % name)
    for tree in (site, entry):
        for call in _gotos(tree):
            if call.args and ast.unparse(call.args[0]).replace('"', "'").endswith(
                    ("URLS['login']", "URLS.get('login')")):
                wrong.append("goto opens URLS['login'] on line %d" % call.lineno)
    return wrong


def _texts(app):
    entry, = list(app.glob("*_docs.py")) + list(app.glob("*_receipts.py"))
    return ((app / ("%s_site.py" % app.name)).read_text(encoding="utf-8-sig"),
            entry.read_text(encoding="utf-8-sig"))


@pytest.mark.parametrize("app", APPS, ids=[a.name for a in APPS])
def test_an_app_opens_its_sign_in_page_through_the_guard(app):
    assert _wrong(app.name, *_texts(app)) == []


def test_there_are_sign_in_pages_to_look_at():
    found = [a.name for a in APPS for t in [_texts(a)]
             if "redirects.open_sign_in(" in t[0] + t[1]]
    assert len(APPS) > 80 and len(found) >= 36 and len(SHOPS) == 14


def test_an_app_with_a_guard_of_its_own_still_opens_a_page_so():
    for slug, name in OWN_GUARD:
        site, entry = _texts(REPO / "apps" / slug)
        assert _wrong(slug + "x", site, entry) == [
            "%s does not open its page through redirects.open_sign_in" % name]


LOGIN = ("def cmd_login(self):\n"
         "    page = self.page()\n"
         "    if not site.is_safe_url(page.url) and tabs.is_own(page):\n"
         "        site.open_front(page)\n")
GOOD = "def open_front(page):\n    return redirects.open_sign_in(page, URLS['home'], is_safe_url)\n"


@pytest.mark.parametrize("site, entry", [
    ("def open_front(page):\n    page.goto(URLS['home'])\n    return is_safe_url(page.url)\n", LOGIN),
    (GOOD.replace("is_safe_url", "lambda url: True"), LOGIN),
    (GOOD.replace("    return", "    page.goto(URLS['home'])\n    return"), LOGIN),
    ("def other(page):\n    pass\n", LOGIN),
    ("def open_sign_in(page):\n    page.goto(SIGN_IN)\n", "x = 1\n"),
    ("def anything(page):\n    page.goto(URLS['login'])\n", "x = 1\n"),
    ("x = 1\n", "def cmd_login(self):\n    self.page().goto(site.URLS['home'])\n"),
    ("x = 1\n", "def cmd_login(self):\n"
                "    redirects.open_sign_in(page, site.URLS['home'], lambda url: True)\n"),
], ids=["plain goto", "no guard", "goto beside it", "not found", "named open_sign_in",
        "the login address", "in cmd_login", "cmd_login with no guard"])
def test_the_census_sees_a_page_opened_unguarded(site, entry):
    assert _wrong("made-up", GOOD, LOGIN) == []
    assert _wrong("made-up", site, entry)


def _module(path):
    """An app's module, loaded on its own, with none of another app's."""
    kept = {n: sys.modules.pop(n) for n in list(sys.modules)
            if n == "storage" or n.endswith(("_site", "_receipts"))}
    sys.path.insert(0, str(path.parent))
    try:
        return importlib.import_module(path.stem)
    finally:
        sys.path.remove(str(path.parent))
        for name in [n for n in sys.modules
                     if n == "storage" or n.endswith(("_site", "_receipts"))]:
            del sys.modules[name]
        sys.modules.update(kept)


@pytest.mark.parametrize("path", SHOPS, ids=[p.parent.name for p in SHOPS])
def test_a_shops_login_refuses_a_redirect_off_its_hosts(path):
    """The shop's page answers with a redirect to another site. That load is
    failed before it is asked, and Login stops."""
    app = _module(path)
    home = app.site.URLS["home"]
    page = Mock(url="about:blank")
    session = page.context.new_cdp_session.return_value
    session.send.return_value = {"frameTree": {"frame": {"id": "main"}}}

    def goto(url, **_):
        assert url == home
        _, paused = session.on.call_args.args
        for n, step in enumerate((home, "https://elsewhere.test/")):
            paused({"frameId": "main", "requestId": str(n), "request": {"url": step}})
        raise RuntimeError("net::ERR_BLOCKED_BY_CLIENT")

    page.goto.side_effect = goto
    cls, = [c for c in vars(app).values() if isinstance(c, type) and hasattr(c, "cmd_login")]
    with pytest.raises(SystemExit) as stop:
        cls.cmd_login(SimpleNamespace(config={}, page=lambda: page))
    assert "did not open" in str(stop.value)
    asked = [c.args for c in session.send.call_args_list if c.args[0].startswith("Fetch.")]
    assert [a[0] for a in asked] == ["Fetch.enable", "Fetch.continueRequest", "Fetch.failRequest"]
    assert asked[2][1]["requestId"] == "1"


@pytest.mark.parametrize("slug, sign_in", [("apple", "https://idmsa.apple.com/appleauth"),
                                           ("uber", "https://auth.uber.com/v2/")])
def test_a_sign_in_on_a_host_nothing_is_read_from_is_let_through(slug, sign_in):
    """Apple's and Uber's sign-in are on hosts their is_safe_url refuses."""
    site = _module(REPO / "apps" / slug / ("%s_receipts.py" % slug)).site
    assert site.is_sign_in_load(site.URLS["home"]) and site.is_sign_in_load(sign_in)
    assert not site.is_safe_url(sign_in)
    assert not site.is_sign_in_load(sign_in.replace(".com/", ".com.elsewhere.test/"))
    assert not site.is_sign_in_load(sign_in.replace("https:", "http:"))
