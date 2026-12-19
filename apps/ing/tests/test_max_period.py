"""Synthetic, offline checks for ING's opt-in ten-year list filter."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ing_site as site


class Option:
    def __init__(self, page):
        self.page = page

    def all_text_contents(self):
        return ["3 Monate", "1 Jahr", "max. Zeitraum (10 Jahre)", "Freier Zeitraum"]

    def inner_text(self):
        return self.page.selected


class Select:
    def __init__(self, page):
        self.page = page

    def is_visible(self):
        return self.page.open

    def locator(self, name):
        assert name in ("option", "option:checked")
        return Option(self.page)

    def select_option(self, *, label):
        self.page.actions.append("choose-period")
        self.page.selected = label


class Selects:
    def __init__(self, page):
        self.page = page

    def count(self):
        return 1

    def nth(self, n):
        assert n == 0
        return Select(self.page)


class Button:
    def __init__(self, page, name):
        self.page, self.name = page, name

    def count(self):
        return 1

    def click(self):
        self.page.actions.append(self.name)
        if self.name == "Filter":
            self.page.open = True
        elif self.page.reset_on_apply:
            self.page.selected = "1 Jahr"


class Page:
    def __init__(self, source):
        self.url = site._AREAS[source]
        self.actions = []
        self.open = False
        self.selected = "1 Jahr"
        self.reset_on_apply = False

    def locator(self, name):
        assert name == "select"
        return Selects(self)

    def get_by_role(self, role, *, name, exact):
        assert role == "button" and exact and name in ("Filter", "Filter anwenden")
        return Button(self, name)

    def wait_for_timeout(self, ms):
        assert ms == 500


@pytest.mark.parametrize("source,tab", [
    ("postbox", ""), ("postbox", "Mia Muster"),
    ("archive", ""), ("archive", "Mia Muster"),
])
def test_filter_applied_for_each_list_and_account(monkeypatch, source, tab):
    page = Page(source)
    monkeypatch.setattr(site, "account_tabs", lambda _: {
        "labels": ["Alex Muster", "Mia Muster"], "selected": 0 if not tab else 1})
    site._max_period(page, source, tab)
    assert page.actions == ["Filter", "choose-period", "Filter anwenden"]
    assert page.selected == "max. Zeitraum (10 Jahre)"


def test_filter_refuses_an_unconfirmed_selection(monkeypatch):
    page = Page("archive")
    page.reset_on_apply = True
    monkeypatch.setattr(site, "account_tabs", lambda _: {
        "labels": ["Alex Muster", "Mia Muster"], "selected": 0})
    with pytest.raises(site.ListStopped, match="was not confirmed"):
        site._max_period(page, "archive", "")


def test_filter_refuses_a_different_account(monkeypatch):
    page = Page("postbox")
    monkeypatch.setattr(site, "account_tabs", lambda _: {
        "labels": ["Alex Muster", "Mia Muster"], "selected": 0})
    with pytest.raises(site.ListStopped, match="another account"):
        site._max_period(page, "postbox", "Mia Muster")
    assert page.actions == []
