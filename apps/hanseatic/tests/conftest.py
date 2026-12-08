"""Shorter waits for the offline Postbox pages of these tests.

The real delivery window is 15 seconds and the settle 3, which a run waits
before its first open and after its last. The test pages deliver within a
second or two, so the windows are cut here, keeping their order (a settle
well past the 300 ms of the test page's second delivery, a window past the
2 s a held open takes after approval)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hanseatic_site as site  # noqa: E402

WINDOW = 3
SETTLE = 1.5


@pytest.fixture(autouse=True)
def short_windows(monkeypatch):
    monkeypatch.setattr(site, "DELIVERY_WINDOW_SECONDS", WINDOW, raising=False)
    monkeypatch.setattr(site, "SETTLE_SECONDS", SETTLE, raising=False)


@pytest.fixture
def quick(monkeypatch):
    """Shorter still, for a test whose page delivers each open at once and
    never late or twice, so no window's length is what it proves. A run
    still listens before its first open and after its last, only briefly,
    and a page is given a moment to draw its Postbox link."""
    monkeypatch.setattr(site, "DELIVERY_WINDOW_SECONDS", 0.6, raising=False)
    monkeypatch.setattr(site, "SETTLE_SECONDS", 0.4, raising=False)
    monkeypatch.setattr(site, "LINK_WAIT_SECONDS", 0.5, raising=False)
