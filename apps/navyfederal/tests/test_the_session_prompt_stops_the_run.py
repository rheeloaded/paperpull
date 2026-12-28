"""Navy Federal asking whether anybody is still there stops the run.

The app pressed the button that keeps the session going, which answers a
dialog at Navy Federal in the person's name (#474). Now it presses nothing,
says to sign in again and stops, and Resume picks up where it stopped.
The page here is made up.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import navyfederal_site as site

LABELS = ("Continue session", "I'm still here", "Stay signed in", "Keep me logged in")


class Page:
    """A signed-in page whose session prompt shows from the start, only
    once an address was opened, or never. Every press is written down."""

    def __init__(self, label="", after_goto=False):
        self.url = "https://digitalomni.navyfederal.org/statements"
        self.label, self.after_goto = label, after_goto
        self.went, self.pressed = [], []

    def get_by_role(self, role, name=None, **_kw):
        up = self.label and (self.went or not self.after_goto)
        return Button(self, bool(up and role == "button" and name.search(self.label)))

    def locator(self, *_a, **_kw):
        return Button(self, False)

    def goto(self, url, **_kw):
        self.went.append(url)

    def wait_for_timeout(self, _ms):
        pass

    def wait_for_selector(self, *_a, **_kw):
        pass


class Button:
    def __init__(self, page, there):
        self.page, self.there = page, there
        self.first = self

    def count(self):
        return int(self.there)

    def nth(self, _i):
        return self

    def is_visible(self):
        return self.there

    def click(self, **_kw):
        self.page.pressed.append(self.page.label)


@pytest.mark.parametrize("label", LABELS)
def test_the_session_prompt_stops_the_run_and_is_never_pressed(capsys, label):
    page = Page(label)
    with pytest.raises(SystemExit) as stopped:
        site.ensure_statements(page)
    assert stopped.value.code == 1
    assert page.pressed == [] and page.went == []
    said = capsys.readouterr().out
    assert "Navy Federal is asking whether you are still there" in said
    assert "sign in again" in said and "Resume then picks up where it stopped" in said


def test_a_prompt_that_shows_once_the_statements_page_drew_stops_the_run_too():
    """Raised inside the try that takes any other failure for a page not
    drawn yet, which must not take this for one."""
    page = Page(LABELS[0], after_goto=True)
    page.wait_for_selector = lambda *_a, **_kw: page.went.append("drawn")
    with pytest.raises(SystemExit):
        site.ensure_statements(page)
    assert page.pressed == [] and page.went == ["drawn"]


def test_a_page_without_the_prompt_is_read_as_before():
    page = Page()
    page.locator = lambda *_a, **_kw: Button(page, True)
    assert site.ensure_statements(page) is True
    assert page.pressed == []
