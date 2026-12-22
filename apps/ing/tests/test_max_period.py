"""Synthetic, offline checks for ING's opt-in ten-year list filter."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ing_site as site


class Locator:
    def __init__(self, page, kind):
        self.page, self.kind = page, kind

    def filter(self, *, has):
        assert self.kind == "forms" and has.kind == "period"
        return self

    @property
    def first(self):
        return self

    def locator(self, name):
        kinds = {
            ("forms", ".account-filters"): "panel",
            ("panel", ".account-filters__time-period select"): "period",
            ("panel", ".account-filters__panel-right"): "right",
            ("period", "option"): "options",
            ("period", "option:checked"): "checked",
        }
        return Locator(self.page, kinds[(self.kind, name)])

    def get_by_role(self, role, *, name, exact):
        assert role == "button" and exact
        kinds = {("forms", "Filter"): "opener",
                 ("right", "Filter anwenden"): "apply"}
        return Locator(self.page, kinds[(self.kind, name)])

    def count(self):
        if self.kind == "forms":
            return self.page.forms
        if self.kind == "list":
            return self.page.lists
        return 1

    def evaluate(self, script, *args):
        assert self.kind == "forms"
        if "f.method.toUpperCase()" in script:
            return self.page.safe_form
        assert "open[0].type" in script
        return self.page.safe_buttons

    def is_visible(self):
        return self.kind != "period" or self.page.open

    def is_enabled(self):
        return True

    def inner_text(self):
        return {"opener": "Filter", "apply": "Filter anwenden",
                "checked": self.page.selected}[self.kind]

    def all_text_contents(self):
        assert self.kind == "options"
        return ["3 Monate", "1 Jahr", "max. Zeitraum (10 Jahre)", "Freier Zeitraum"]

    def select_option(self, *, label):
        assert self.kind == "period"
        self.page.actions.append("choose-period")
        self.page.selected = label

    def click(self):
        self.page.actions.append(self.kind)
        if self.kind == "opener":
            self.page.open = True
        elif self.page.reset_on_apply:
            self.page.selected = "1 Jahr"


class Response:
    url = site._AREAS["postbox"]

    def __init__(self, page):
        self.page = page
        self.status = page.status
        self.request = type("Request", (), {"method": "POST", "resource_type": "xhr"})()

    def finished(self):
        self.page.actions.append("response-finished")


class ExpectResponse:
    def __init__(self, page, predicate):
        self.page, self.predicate = page, predicate

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.value = Response(self.page)
        self.value.url = site._AREAS[self.page.source]
        if not self.page.answer or not self.predicate(self.value):
            raise site.ListStopped("the ING document filter did not answer")


class Page:
    def __init__(self, source):
        self.url = site._AREAS[source]
        self.source = source
        self.actions = []
        self.open = False
        self.selected = "1 Jahr"
        self.reset_on_apply = False
        self.safe_form = True
        self.safe_buttons = True
        self.forms = self.lists = 1
        self.answer = True
        self.status = 200

    def locator(self, name):
        return Locator(self, {"form": "forms",
                              ".account-filters__time-period select": "period",
                              ".ibbr-table-wrapper-postbox": "list"}[name])

    def expect_response(self, predicate, *, timeout):
        assert timeout == 15000
        return ExpectResponse(self, predicate)


@pytest.mark.parametrize("source,tab", [
    ("postbox", ""), ("postbox", "Mia Muster"),
    ("archive", ""), ("archive", "Mia Muster"),
])
def test_filter_applied_for_each_list_and_account(monkeypatch, source, tab):
    page = Page(source)
    monkeypatch.setattr(site, "account_tabs", lambda _: {
        "labels": ["Alex Muster", "Mia Muster"], "selected": 0 if not tab else 1})
    site._max_period(page, source, tab)
    assert page.actions == ["opener", "choose-period", "apply", "response-finished"]
    assert page.selected == "max. Zeitraum (10 Jahre)"


@pytest.mark.parametrize("attribute,value", [
    ("forms", 2), ("lists", 2), ("safe_form", False), ("safe_buttons", False),
])
def test_filter_refuses_untrusted_scope_before_any_press(monkeypatch, attribute, value):
    page = Page("postbox")
    setattr(page, attribute, value)
    monkeypatch.setattr(site, "account_tabs", lambda _: {"labels": [], "selected": None})
    with pytest.raises(site.ListStopped):
        site._max_period(page, "postbox", "")
    assert page.actions == []


def test_filter_refuses_an_unconfirmed_selection(monkeypatch):
    page = Page("archive")
    page.reset_on_apply = True
    monkeypatch.setattr(site, "account_tabs", lambda _: {
        "labels": ["Alex Muster"], "selected": 0})
    with pytest.raises(site.ListStopped, match="was not confirmed"):
        site._max_period(page, "archive", "")


def test_filter_refuses_a_missing_list_response(monkeypatch):
    page = Page("postbox")
    page.answer = False
    monkeypatch.setattr(site, "account_tabs", lambda _: {"labels": [], "selected": None})
    with pytest.raises(site.ListStopped, match="did not answer"):
        site._max_period(page, "postbox", "")


def test_filter_refuses_a_failed_list_response(monkeypatch):
    page = Page("postbox")
    page.status = 500
    monkeypatch.setattr(site, "account_tabs", lambda _: {"labels": [], "selected": None})
    with pytest.raises(site.ListStopped, match="did not succeed"):
        site._max_period(page, "postbox", "")


def test_filter_refuses_a_different_account(monkeypatch):
    page = Page("postbox")
    monkeypatch.setattr(site, "account_tabs", lambda _: {
        "labels": ["Alex Muster", "Mia Muster"], "selected": 0})
    with pytest.raises(site.ListStopped, match="another account"):
        site._max_period(page, "postbox", "Mia Muster")
    assert page.actions == []


@pytest.mark.parametrize("label,action,allowed", [
    ("Filter", "click", True),
    ("max. Zeitraum (10 Jahre)", "select", True),
    ("Filter anwenden", "click", True),
    ("Filter anwenden", "select", False),
    ("Überweisung senden", "click", False),
    ("Filter ändern", "click", False),
])
def test_period_guard(label, action, allowed):
    assert site.is_safe_period_control(label, action) is allowed


def test_account_is_checked_after_the_filtered_rows_are_read(monkeypatch):
    page = Page("postbox")
    seen = []
    monkeypatch.setattr(site, "_open_area", lambda *a, **k: True)
    monkeypatch.setattr(site, "_enter_account", lambda *a: None)
    monkeypatch.setattr(site, "_max_period", lambda *a: {
        "labels": ["Home", "Other"], "selected": 0})

    def read_rows(*args):
        seen.append("rows")
        return {"rows": [], "truncated": False, "settled": True,
                "pagination": 0, "empty": True}

    monkeypatch.setattr(site, "_look", read_rows)

    def tabs(*args):
        assert seen == ["rows"]
        return {"labels": ["Home", "Other"], "selected": 1}

    monkeypatch.setattr(site, "account_tabs", tabs)
    with pytest.raises(site.ListStopped, match="changed the account"):
        site._read_area(page, "postbox", {"read_max_period": True})


def test_resume_rediscovers_after_period_change(monkeypatch):
    import ing_docs
    from paperpull_core import listing

    events = []

    class Run:
        config = {"read_max_period": True}
        stats = {}

        def cmd_discover(self):
            events.append("discover")

        def _select(self):
            events.append("select")
            return []

    monkeypatch.setattr(listing, "last_period", lambda _: "")
    monkeypatch.setattr(listing, "resume_batch", lambda run: (run._select(), 0))
    monkeypatch.setattr(listing, "resume", lambda *a, **k: events.append("resume"))
    ing_docs.App.cmd_resume(Run())
    assert events == ["discover", "select", "resume"]


def test_resume_reuses_matching_ten_year_listing(monkeypatch):
    import ing_docs
    from paperpull_core import listing

    events = []

    class Run:
        config = {"read_max_period": True}
        stats = {}

        def cmd_discover(self):
            events.append("discover")

        def _select(self):
            return []

    monkeypatch.setattr(listing, "last_period", lambda _: "max_10_years")
    monkeypatch.setattr(listing, "resume_batch", lambda _: ([], 0))
    monkeypatch.setattr(listing, "resume", lambda *a, **k: events.append("resume"))
    ing_docs.App.cmd_resume(Run())
    assert events == ["resume"]
