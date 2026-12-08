"""The 0.74.0 cases of a year before a card was opened, on the early end.

As test_the_0_73_cases_on_the_early_end does for the 0.73.0 cases, each
runs again with the settle time well below the row timeout, so a wait
that hears a tied empty answer can end on it (#256, after 0.74.0).
"""
import inspect
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import chase_site as site  # noqa: E402
import test_a_card_year_before_the_card_opened as cases  # noqa: E402

make_app = cases.make_app

# Only the cases that drive the page. A pure table never waits, so it
# proves nothing new here.
for _name, _case in list(vars(cases).items()):
    if (_name.startswith("test_") and callable(_case)
            and "open_statements" in inspect.signature(_case).parameters):
        globals()[_name] = _case
RERUN = sum(1 for _name in globals() if _name.startswith("test_"))

# How many waits in this module ended on the answer, and how many cases
# drove the page, so the module can show it reached the early end.
ENDED = {"answered": 0, "cases": set()}


def early_end(monkeypatch, request):
    """The settle well below the row timeout, and each wait's ending
    counted."""
    monkeypatch.setattr(site, "_PERSONAL_ROWS_TIMEOUT_MS", 600)
    monkeypatch.setattr(site, "_EMPTY_ANSWER_SETTLE_MS", 100)
    real = site._wait_for_personal_card_rows

    def counted(page, account, year, *args, **kw):
        got = real(page, account, year, *args, **kw)
        if (kw.get("why") or {}).get("why") == "answered":
            ENDED["answered"] += 1
        return got
    monkeypatch.setattr(site, "_wait_for_personal_card_rows", counted)
    ENDED["cases"].add(request.function.__name__)


@pytest.fixture
def open_statements(monkeypatch, request):
    steps = cases.drive_statements(monkeypatch, None)
    opener = next(steps)
    early_end(monkeypatch, request)
    yield opener
    for _ in steps:
        pass


def test_some_wait_of_this_module_ended_on_the_answer():
    """Runs last. With every case of the module run, at least one wait
    ended on Chase's tied empty answer, so the 0.74.0 cases above did
    reach the early end and did not only run out."""
    if len(ENDED["cases"]) < RERUN:
        pytest.skip("only part of the module ran")
    assert ENDED["answered"] > 0
