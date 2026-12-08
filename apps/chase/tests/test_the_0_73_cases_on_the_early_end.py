"""The 0.73.0 cases of a card year Chase says is empty, on the early end.

Those cases run with a row timeout below the settle time, so their waits
only ever run out. Here each runs again with the settle time well below
the timeout, so every wait that hears a tied empty answer can end on it
(#256, after 0.74.0), and each must still come out as it did.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import chase_site as site  # noqa: E402
import test_a_card_year_chase_says_is_empty as cases  # noqa: E402

make_app = cases.make_app

for _name, _case in vars(cases).items():
    if _name.startswith("test_") and callable(_case):
        globals()[_name] = _case


def early_end(monkeypatch):
    monkeypatch.setattr(site, "_PERSONAL_ROWS_TIMEOUT_MS", 1200)
    monkeypatch.setattr(site, "_EMPTY_ANSWER_SETTLE_MS", 100)


@pytest.fixture(params=[None, "own"], ids=["address fixed", "address follows the card"])
def open_statements(monkeypatch, request):
    steps = cases.drive_statements(monkeypatch, request.param)
    opener = next(steps)
    early_end(monkeypatch)
    yield opener
    for _ in steps:
        pass
