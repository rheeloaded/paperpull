"""Every app asks pip for the same packages, for a Playwright its code runs on, and for none newer than CI tests.

Each app keeps a requirements.txt of its own, because each can still be set
up on its own, and its setup.bat and setup.command install from that file
before the shared core. The packaged apps and the server image never read
it. They install from locks of exact versions, written from the pins in
packaging/requirements.in and server/requirements.in.

A hundred and four copies drifted apart. By November 2026 ninety-eight
asked for Playwright 1.44 and four for 1.51, the release that gave
Locator.filter its visible option. AmFam passes that option too but was one
of the ninety-eight, so a setup that kept an older Playwright would have
stopped in AmFam's survey with a TypeError. Amex Banking accepted any pypdf
from 3.17 and PG&E named none, which the core installed next covered with
its own pypdf floor.

So every app's list is exactly APP_REQUIREMENTS, and the Playwright floor
there and in the core's test extra is at least what each option in
FILTER_OPTIONS needs wherever an app or the core passes it to
Locator.filter. Only those options are checked, not every newer Playwright
call. Raising a floor means changing APP_REQUIREMENTS and every app's file
together, and test_every_app_asks_for_the_same_packages names each file
still to change.

The Playwright line has a cap as well. Setup installs the newest release a
list allows, and it never asks pip to upgrade, so a venv made after a new
Playwright reached PyPI holds that release while CI, the packaged apps and
the server image run the one the pins name. Playwright 1.65 reached PyPI
on 2026-11-09 and setup took it, untested. On 1.65.2 a page's text hands
Python half of a character where 1.64 gave U+FFFD, which characters.py
relies on, so a printed line holding one stopped a run, and the core's
test kit imports a module 1.65 moved. So the cap admits the release
packaging/requirements.in and server/requirements.in pin and nothing from
the minor release after it, gui/pyproject.toml and the core's test extra
ask for exactly what the apps do, and moving the pins means moving the cap
in the same change.
"""
import ast
import functools
import os
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

REPO = Path(__file__).resolve().parents[2]

APP_REQUIREMENTS = (
    "playwright>=1.51,<1.65",
    "pypdf>=6.21.4",
    "pytest>=8.0",
)

# What CI, the packaged apps and the server image install, exact versions.
PINNED = (REPO / "packaging" / "requirements.in", REPO / "server" / "requirements.in")

# A keyword of Locator.filter and the Playwright release that added it.
FILTER_OPTIONS = {
    "visible": Version("1.51"),
}

# The folders an app keeps beside its own code that hold no code of its own,
# and the copies a build or an install leaves beside it
# (test_no_census_reads_a_copy_a_build_made).
NOT_CODE = {"tests", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules",
            "build", "dist", "site-packages"}


def _key(req: Requirement):
    return (canonicalize_name(req.name), frozenset(req.extras), str(req.specifier), str(req.marker or ""))


def _asked(path: Path) -> set:
    """What a requirements.txt asks for, comments and blank lines left out,
    so line endings and spacing never count as a difference."""
    asked = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            asked.add(_key(Requirement(line)))
    return asked


def _app_folders():
    return sorted(p for p in (REPO / "apps").iterdir() if p.is_dir() and not p.name.startswith((".", "_")))


def _floor_of(lines, name: str):
    """The lowest version a list of requirement lines accepts for one package."""
    for line in lines:
        req = Requirement(line)
        if canonicalize_name(req.name) == canonicalize_name(name):
            floors = [Version(s.version) for s in req.specifier if s.operator in (">=", "==", "~=")]
            return max(floors, default=None)
    return None


def test_every_app_has_a_requirements_file():
    folders = _app_folders()
    assert len(folders) > 50, "found only %d app folders under %s" % (len(folders), REPO / "apps")
    missing = [p.name for p in folders if not (p / "requirements.txt").is_file()]
    assert not missing, "these apps have no requirements.txt: " + ", ".join(missing)


def test_every_app_asks_for_the_same_packages():
    wanted = {_key(Requirement(line)) for line in APP_REQUIREMENTS}
    differ = []
    for folder in _app_folders():
        path = folder / "requirements.txt"
        if not path.is_file():
            continue
        have = _asked(path)
        if have != wanted:
            lines = [ln.split("#", 1)[0].strip() for ln in path.read_text(encoding="utf-8").splitlines()]
            differ.append("%s asks for %s" % (folder.name, ", ".join(ln for ln in lines if ln) or "nothing"))
    assert not differ, ("every app's requirements.txt should be exactly %s, and these differ:\n  %s"
                        % (", ".join(APP_REQUIREMENTS), "\n  ".join(differ)))


def _sources():
    """Every Python file of the apps and the core, tests and environments left out."""
    roots = [*_app_folders(), REPO / "core" / "paperpull_core"]
    for root in roots:
        for here, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in NOT_CODE and not d.startswith("."))
            for name in sorted(files):
                if name.endswith(".py"):
                    yield Path(here) / name


@functools.lru_cache(maxsize=None)
def _filter_options_used():
    """{option: files} for each option in FILTER_OPTIONS that an app or the
    core passes to a .filter(...) call. Python's own filter() is a bare name,
    so it is never counted."""
    used = {}
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        # Parsing every file is most of the time this census takes, and a
        # file with no ".filter(" in its text can hold no such call.
        if ".filter(" not in text:
            continue
        tree = ast.parse(text, filename=str(path))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "filter"):
                for kw in node.keywords:
                    if kw.arg in FILTER_OPTIONS:
                        used.setdefault(kw.arg, set()).add(path.relative_to(REPO).as_posix())
    return {opt: tuple(sorted(files)) for opt, files in used.items()}


def _too_old_for(floor, where):
    return [
        "%s: filter(%s=...) needs Playwright %s, used in %s"
        % (where, opt, FILTER_OPTIONS[opt], ", ".join(files))
        for opt, files in sorted(_filter_options_used().items())
        if floor is None or FILTER_OPTIONS[opt] > floor
    ]


def test_the_playwright_floor_covers_every_filter_option_in_use():
    floor = _floor_of(APP_REQUIREMENTS, "playwright")
    assert floor is not None, "APP_REQUIREMENTS names no Playwright floor"
    too_old = _too_old_for(floor, "apps/*/requirements.txt asks for playwright>=%s" % floor)
    assert not too_old, "\n".join(too_old)


def test_the_cores_test_extra_asks_for_a_playwright_the_apps_run_on():
    """The core's browser tests drive apps' own code, Wells Fargo's accounts
    menu among them, so pip install -e "core[test]" needs the same floor."""
    data = tomllib.loads((REPO / "core" / "pyproject.toml").read_text(encoding="utf-8"))
    test_extra = data["project"]["optional-dependencies"]["test"]
    floor = _floor_of(test_extra, "playwright")
    too_old = _too_old_for(floor, "core/pyproject.toml's test extra asks for playwright>=%s" % floor)
    assert not too_old, "\n".join(too_old)


def _playwright_of(lines):
    """The Playwright requirement among requirement lines, None when there is none."""
    for line in lines:
        req = Requirement(line)
        if canonicalize_name(req.name) == "playwright":
            return req
    return None


def _pinned_playwright(path: Path) -> Version:
    """The exact Playwright release a file of pins names, in its one line.
    A second line, one for another platform say, would go unchecked."""
    rel = path.relative_to(REPO).as_posix()
    found = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        req = Requirement(line) if line else None
        if req is not None and canonicalize_name(req.name) == "playwright":
            found.append(req)
    assert len(found) == 1, "%s should pin Playwright in one line, and has %d" % (rel, len(found))
    exact = [s.version for s in found[0].specifier if s.operator == "=="]
    assert len(exact) == 1, "%s names Playwright without one exact version, %s" % (rel, found[0])
    return Version(exact[0])


def test_the_gui_and_the_cores_test_extra_ask_for_the_playwright_the_apps_do():
    """gui/pyproject.toml, which uv builds gui/.venv from, and the core's test
    extra ask for Playwright exactly as every app's list does, floor and cap
    alike, so no way of setting up installs a Playwright the apps' lists keep
    out."""
    want = _playwright_of(APP_REQUIREMENTS).specifier
    gui = tomllib.loads((REPO / "gui" / "pyproject.toml").read_text(encoding="utf-8"))
    core = tomllib.loads((REPO / "core" / "pyproject.toml").read_text(encoding="utf-8"))
    lists = {"gui/pyproject.toml": gui["project"]["dependencies"],
             "core/pyproject.toml's test extra": core["project"]["optional-dependencies"]["test"]}
    differ = []
    for where, lines in lists.items():
        req = _playwright_of(lines)
        if req is None or req.specifier != want:
            differ.append("%s asks for %s" % (where, req or "no Playwright"))
    assert not differ, ("these should ask for playwright%s, as every app's list does:\n  %s"
                        % (want, "\n  ".join(differ)))


def test_the_playwright_cap_admits_the_pinned_release_and_no_later_minor():
    """Setup installs the newest Playwright the lists allow, and CI, the
    packaged apps and the server image run the release the pins name. So the
    lists admit that release and nothing from the minor release after it, and
    moving the pins means moving the cap with them."""
    spec = _playwright_of(APP_REQUIREMENTS).specifier
    wrong = []
    for path in PINNED:
        rel = path.relative_to(REPO).as_posix()
        pin = _pinned_playwright(path)
        after = Version("%d.%d.0" % (pin.major, pin.minor + 1))
        # A cap is an upper bound every later release stays above. One that
        # only leaves releases out, !=1.65.* say, lets 1.66 and 2.0 in.
        capped = any((s.operator == "<" and Version(s.version) <= after)
                     or (s.operator == "<=" and Version(s.version) < after) for s in spec)
        if not spec.contains(pin, prereleases=True):
            wrong.append("playwright%s keeps out %s, the release %s pins" % (spec, pin, rel))
        if not capped or spec.contains(after, prereleases=True):
            wrong.append("playwright%s lets setup install %s or later, past the %d.%d that %s pins "
                         "and CI tests" % (spec, after, pin.major, pin.minor, rel))
    assert not wrong, "\n".join(wrong)


def test_the_scan_finds_the_filter_calls_it_is_meant_to():
    """The floor tests are only as good as the scan, so the scan must see the
    calls that raised the floor in the first place."""
    seen = _filter_options_used().get("visible", ())
    for app in ("amfam", "wellsfargo"):
        assert any(f.startswith("apps/%s/" % app) for f in seen), (
            "the scan found no filter(visible=...) in apps/%s, which uses it" % app)
