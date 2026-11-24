"""Every app asks pip for the same packages, at floors its code can run on.

Each app keeps a requirements.txt of its own, because each can still be set
up on its own, and its setup.bat and setup.command install from that file.
The packaged apps and the server image never read it. They install from
locks of exact versions, which test_uv_matches_requirements holds to
gui/pyproject.toml.

A hundred and four copies of three lines drifted apart. By November 2026
six read differently. Amex Banking accepted any pypdf from 3.17, below the
floor the pypdf security fixes set, and PG&E named no pypdf at all. Four
asked for Playwright 1.51 while the other ninety-eight asked for 1.44, and
AmFam, one of the ninety-eight, calls Locator.filter(visible=...), which
Playwright added in 1.51. A setup that kept an older Playwright would have
stopped in AmFam with a TypeError.

So every app's list is exactly APP_REQUIREMENTS, and its Playwright floor is
at least the version that the newest Locator option any app or the core
uses needs. Raising a floor means changing APP_REQUIREMENTS and every app's
file together, and the first test names each file still to change.
"""
import ast
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

REPO = Path(__file__).resolve().parents[2]

APP_REQUIREMENTS = (
    "playwright>=1.51",
    "pypdf>=6.21.4",
    "pytest>=8.0",
)

# A keyword of Locator.filter and the Playwright release that added it.
FILTER_OPTIONS = {
    "visible": Version("1.51"),
}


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


def _floor(name: str):
    """The lowest version APP_REQUIREMENTS accepts for one package."""
    for line in APP_REQUIREMENTS:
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
    for folder in _app_folders():
        for path in sorted(folder.rglob("*.py")):
            rel = path.relative_to(folder).parts
            if "tests" in rel or any(part.startswith(".") for part in rel):
                continue
            yield path
    yield from sorted((REPO / "core" / "paperpull_core").rglob("*.py"))


def _filter_options_used():
    """{option: [file, ...]} for every x.filter(option=...) call in the apps
    and the core. A bare filter() is Python's own and is left out."""
    used = {}
    for path in _sources():
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "filter"):
                for kw in node.keywords:
                    if kw.arg in FILTER_OPTIONS:
                        used.setdefault(kw.arg, set()).add(path.relative_to(REPO).as_posix())
    return used


def test_the_playwright_floor_covers_every_filter_option_in_use():
    floor = _floor("playwright")
    assert floor is not None, "APP_REQUIREMENTS names no Playwright floor"
    too_new = [
        "filter(%s=...) needs Playwright %s, used in %s" % (opt, FILTER_OPTIONS[opt], ", ".join(sorted(files)))
        for opt, files in sorted(_filter_options_used().items())
        if FILTER_OPTIONS[opt] > floor
    ]
    assert not too_new, ("APP_REQUIREMENTS asks for playwright>=%s, too old for:\n  %s"
                         % (floor, "\n  ".join(too_new)))


def test_the_scan_finds_the_filter_calls_it_is_meant_to():
    """The floor test is only as good as the scan, so the scan must see the
    calls that raised the floor in the first place."""
    seen = _filter_options_used().get("visible", set())
    for app in ("amfam", "wellsfargo"):
        assert any(f.startswith("apps/%s/" % app) for f in seen), (
            "the scan found no filter(visible=...) in apps/%s, which uses it" % app)
