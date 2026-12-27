"""Which of the core suite's five runs a test file of core/tests belongs to.

The core's tests run as five suites, core, core-more, core-censuses-1,
core-censuses-2 and core-browsers. Whole, core was the longest suite on CI
by far. Since CI went to six parts it ran alone in part 1, 36 to 45
minutes against the job's limit of 45 while the other five parts took 25
to 28, and two runs of 12 were stopped at the limit with nothing failed.
Here, a whole run of every suite took about as long as core alone.

So on 2026-10-13 the browser files left it for core-browsers (f7d6e9bf).
By 2026-10-18 core alone took 1636 to 2278 s on CI, 27 to 38 minutes of
its part, and part 1 of the 0.56.0 tag was canceled at the limit. So the
censuses left core as well, for one suite of their own. By 0.73.0 that
suite took 2,113 s on CI, past an average part of ten, and parts 1 and 10
of a main run were canceled at the limit. So on 2026-11-30 the censuses
became two halves, by name. By 2026-12-26 what stayed in core, 15,300
tests, took up to 1,980 s on CI's Windows runners, and the part that held it
ran up to 45 minutes and was sometimes stopped at its limit. So that became
two suites by name as well, core and core-more.

A file goes to core-browsers when its own code calls Playwright or one of
the core testkit's real-browser helpers, read with ast so a word in a
docstring or a comment does not count. Of the rest, a census is a file
named for what every app or every receipt does or what no app does
(CENSUS_NAMES). Every other file, a new one included, goes to core when its
name, in lower case, sorts before CORE_MORE_FROM, and to core-more
otherwise. The privacy canary is always in core, so the suite the runner
holds to the canary is still core.

A census goes to core-censuses-1 when its name, in lower case, sorts
before SECOND_HALF_FROM, and to core-censuses-2 otherwise. That reads the
file's own name alone, never how many censuses there are, so a new census
never moves another, and every name sorts one side or the other. The line
was drawn where the censuses' own times here divide about evenly (see
SECOND_HALF_FROM). The five come from one rule read in order, so every
file runs in exactly one of them, and a file this rule misplaces costs
only balance, never a test.

The runner names the part in PAPERPULL_CORE_PART and loads this plugin with
-p core_part. Without that variable, or with a name that is not one of the
five, it ignores nothing, so pytest run by hand in core/ still runs every
test.
"""
import ast
import fnmatch
import os
from pathlib import Path

PART = "PAPERPULL_CORE_PART"
CORE = "core"
CORE_MORE = "core-more"
CENSUSES_1 = "core-censuses-1"
CENSUSES_2 = "core-censuses-2"
BROWSERS = "core-browsers"
# The five, the canary's first. The runner runs them in this order.
PARTS = (CORE, CORE_MORE, CENSUSES_1, CENSUSES_2, BROWSERS)

# The names a census of the core's tests goes by, one claim about every app,
# every receipt app or every press, or about none of them. A new census
# named the same way joins a half of the censuses with no list to keep. One
# that drives a browser goes to core-browsers all the same.
CENSUS_NAMES = ("test_every_*", "test_no_*")

# Where the second half of the censuses begins, by name in lower case. A
# census whose name sorts before it runs in core-censuses-1, every other in
# core-censuses-2. Timed here one file at a time on 2026-11-30, the 42
# censuses before it took 1,417 of the 104 censuses' 2,794 s, 51 percent.
SECOND_HALF_FROM = "test_every_app_s"

# Where core-more begins, among the files that are neither censuses nor
# browser files, by name in lower case. Timed here on 2026-12-26, the files
# before test_download took 465 of those files' 992 s, 47 percent. But on
# CI the same line divided them 407 to 814 s, the median of five runs on
# 2026-12-27, 33 to 67 percent. Here that day, by pytest's own count of
# each test, core took 310 s and core-more 375 s, so on CI core ran about
# 1.3 times as long and core-more about 2.2 times. So the line moved past
# the next file by name, which took 99 s here and so about 216 s on CI,
# and CI should divide them about 623 to 598 s.
CORE_MORE_FROM = "test_download_again_keeps_a_saved_r"

# Calls that start or drive a real browser, Playwright's own and the core
# testkit's helpers that open one. The tab and fresh-browser censuses use
# stand-ins, so they stay out of core-browsers.
DRIVES = frozenset({
    "sync_playwright", "async_playwright", "launch", "launch_persistent_context",
    "connect_over_cdp", "new_page", "new_context",
    "drawn_browser", "open_tab", "tabs_of", "keep_only", "_start_fresh_browser", "close_tab",
})

# Always in core, never core-more, whatever they call and however they are named. The canary
# holds the promise that a failure file carries no page content, and the
# runner refuses a run that holds core unless every test of it ran there.
KEPT_IN_CORE = frozenset({"test_failure_canary.py"})


# pytest's own default for the files it collects tests from. The hook reads
# the run's python_files, so a pattern set in pytest.ini counts too. A file
# pytest collects that this did not count as a test file would be left out
# of no suite and so run in every one.
PYTHON_FILES = ("test_*.py", "*_test.py")


def is_test_file(path, patterns=PYTHON_FILES) -> bool:
    name = Path(path).name
    return name.endswith(".py") and any(fnmatch.fnmatch(name, p) for p in patterns)


def drives_a_browser(path) -> bool:
    """Whether the file's code calls one of DRIVES. A file that does not
    parse does not, so it stays out of core-browsers, where its error shows
    in the part every process puts it in. A file that cannot be read raises
    OSError, since another part's process may read it a moment later and
    place it elsewhere (pytest_ignore_collect)."""
    try:
        tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    except (SyntaxError, ValueError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else None
            if name in DRIVES:
                return True
    return False


def is_census(path) -> bool:
    name = Path(path).name
    return any(fnmatch.fnmatch(name, p) for p in CENSUS_NAMES)


def census_half(path) -> str:
    """core-censuses-1 or core-censuses-2, for a census, by its name alone."""
    return CENSUSES_1 if Path(path).name.lower() < SECOND_HALF_FROM else CENSUSES_2


def rest_half(path) -> str:
    """core or core-more, for a file that is neither a census nor drives a
    browser, by its name alone."""
    return CORE if Path(path).name.lower() < CORE_MORE_FROM else CORE_MORE


def part_of(path) -> str:
    """One of PARTS, for a test file of core/tests. The canary first, then
    a browser, then a census by its name, and core or core-more for the
    rest, by name too."""
    if Path(path).name in KEPT_IN_CORE:
        return CORE
    if drives_a_browser(path):
        return BROWSERS
    return census_half(path) if is_census(path) else rest_half(path)


def pytest_ignore_collect(collection_path, config):
    want = os.environ.get(PART, "")
    patterns = config.getini("python_files") if config is not None else PYTHON_FILES
    if want not in PARTS or not is_test_file(collection_path, patterns or PYTHON_FILES):
        return None
    try:
        part = part_of(collection_path)
    except OSError:
        # Each part's process reads the file for itself, so one that could
        # not read it, while the others could, would leave it out of every
        # part. So it is kept here too, and at worst it runs twice.
        return None
    return True if part != want else None
