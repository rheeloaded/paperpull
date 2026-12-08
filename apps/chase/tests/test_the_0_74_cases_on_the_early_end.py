"""The 0.74.0 cases of a year before a card was opened, on the early end.

As test_the_0_73_cases_on_the_early_end does for the 0.73.0 cases, each
runs again with the settle time well below the row timeout, so a wait
that hears a tied empty answer can end on it (#256, after 0.74.0).
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import chase_site as site  # noqa: E402
import test_a_card_year_before_the_card_opened as cases  # noqa: E402

make_app = cases.make_app

for _name, _case in vars(cases).items():
    if _name.startswith("test_") and callable(_case):
        globals()[_name] = _case


@pytest.fixture
def open_statements(monkeypatch):
    steps = cases.drive_statements(monkeypatch, None)
    opener = next(steps)
    monkeypatch.setattr(site, "_PERSONAL_ROWS_TIMEOUT_MS", 1200)
    monkeypatch.setattr(site, "_EMPTY_ANSWER_SETTLE_MS", 100)
    yield opener
    for _ in steps:
        pass
