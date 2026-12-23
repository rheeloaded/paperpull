"""Where the site layer stops and the interceptor takes over.

T-Mobile fires an ordinary download today, which is the simplest case
there is, and that is exactly why the split has to be pinned here. A
route that quietly went back to clicking and catching its own download
would pass every other test in this app.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tmobile_site as site


# -- the handover to the interceptor ------------------------------------------

class _Btn:
    def __init__(self, label="Download detailed bill", n=1):
        self.label, self.n, self.clicks = label, n, []
        self.first = self

    def count(self):
        return self.n

    def get_attribute(self, name, **kw):
        return self.label

    def inner_text(self, **kw):
        return self.label

    def is_enabled(self):
        return True

    def scroll_into_view_if_needed(self, **kw):
        pass

    def click(self, **kw):
        self.clicks.append(1)


class _Page:
    def __init__(self, url="https://www.t-mobile.com/bill/historical", btn=None):
        self.url, self._btn = url, btn if btn is not None else _Btn()

    def get_by_role(self, role, name=None):
        return self._btn

    def evaluate(self, *a, **k):
        return None


def test_the_route_hands_over_a_request_and_does_not_click(monkeypatch):
    """The whole point of the split. The site layer stops at the control,
    so every way of catching a document can be armed before it fires."""
    monkeypatch.setattr(site, "dismiss_overlay", lambda p: None)
    btn = _Btn()
    req = site.bill_request(_Page(btn=btn), "2026-08-12")
    assert req is not None
    assert btn.clicks == [], "the route clicked instead of handing over"
    assert callable(req.trigger)
    req.trigger()
    assert btn.clicks == [1]


def test_the_request_carries_the_bill_date_to_check_against(monkeypatch):
    """A history row shows no amount and no document number, so the date
    is the only fact there is."""
    monkeypatch.setattr(site, "dismiss_overlay", lambda p: None)
    req = site.bill_request(_Page(), "2026-08-12")
    assert req.expect.date == "2026-08-12"
    assert sorted(req.expect.strong()) == ["date"]


def test_a_bill_with_no_control_hands_over_nothing(monkeypatch):
    monkeypatch.setattr(site, "dismiss_overlay", lambda p: None)
    assert site.bill_request(_Page(btn=_Btn(n=0)), "2026-08-12") is None


def test_a_control_the_guard_refuses_hands_over_nothing(monkeypatch):
    """A route that handed over a forbidden control would have the
    interceptor press it, which is worse than the old shape rather than
    better."""
    monkeypatch.setattr(site, "dismiss_overlay", lambda p: None)
    assert not site.is_safe_control("Cancel plan")
    assert site.bill_request(_Page(btn=_Btn("Cancel plan")), "2026-08-12") is None


def test_a_nonsense_date_hands_over_nothing(monkeypatch):
    monkeypatch.setattr(site, "dismiss_overlay", lambda p: None)
    assert site.bill_request(_Page(), "not-a-date") is None


def test_the_hint_says_this_provider_fires_an_ordinary_download(monkeypatch):
    """A hint reorders how the race is read and never restricts it, so a
    T-Mobile that switches to an inline tab tomorrow still works."""
    from paperpull_core import delivery
    monkeypatch.setattr(site, "dismiss_overlay", lambda p: None)
    req = site.bill_request(_Page(), "2026-08-12")
    assert req.hints == (delivery.DOWNLOAD,)
    assert delivery._order(req.hints)[0] == delivery.DOWNLOAD
    assert set(delivery._order(req.hints)) == {
        delivery.DOWNLOAD, delivery.RESPONSE, delivery.TAB, delivery.FOLDER}


def test_a_date_that_splits_into_three_parts_but_is_not_a_date():
    """The guard used to cover only the unpacking. "not-a-date" splits
    into three parts too, so the failure came out of int() one line
    later and took the whole run down instead of skipping one bill."""
    assert site._btn_re_for("not-a-date") is None
    assert site._btn_re_for("2026-13-01") is None
    assert site._btn_re_for("2026-00-15") is None
    assert site._btn_re_for("2026-08-99") is None
    assert site._btn_re_for("") is None
    assert site._btn_re_for(None) is None
    assert site._btn_re_for("2026-08-12") is not None


@pytest.mark.parametrize("mode", ["discover", "pilot", "all"])
@pytest.mark.parametrize("stalled", [True, False])
def test_discovery_stops_with_a_partial_list(tmp_path, monkeypatch, mode, stalled):
    from unittest.mock import Mock

    import tmobile_docs
    from paperpull_core import listing, testkit

    pager = _Btn("View more")
    pager.is_visible = lambda: True
    pager.click = Mock(side_effect=None if stalled else TimeoutError)
    page = _Page(btn=pager)
    page.wait_for_timeout = Mock()
    details = Mock()
    details.count.return_value = 1
    details.nth.return_value = _Btn("Aug 12, 2026 Download detailed bill PDF")
    app = testkit.receipt_app(tmobile_docs, tmp_path, default_start_date="")
    app.page = lambda: page
    app.check_session = lambda page: None
    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    monkeypatch.setattr(site, "_detailed_buttons", lambda page: details)

    testkit.check_partial_listing(app, mode)
    if stalled:
        assert pager.click.call_count == 30
    assert len(app.discovery.data) == 1
    assert listing.last(app) == listing.STOPPED


@pytest.mark.parametrize("last_page", [True, False])
def test_the_last_allowed_press_finishes_only_if_the_control_is_gone(last_page):
    pager = _Btn("Show more")
    pager.is_visible = lambda: len(pager.clicks) < 30 or not last_page
    page = _Page(btn=pager)
    page.wait_for_timeout = lambda ms: None
    assert site.expand_all(page) is last_page
    assert len(pager.clicks) == 30


def test_expansion_waits_for_the_page_to_draw_after_a_press():
    from unittest.mock import Mock

    pager = _Btn("Show more")
    page = _Page(btn=pager)
    page.wait_for_timeout = Mock()
    pager.is_visible = lambda: not page.wait_for_timeout.called
    assert site.expand_all(page)
    assert len(pager.clicks) == 1
    page.wait_for_timeout.assert_called_once_with(1500)


@pytest.mark.parametrize("stays_visible", [False, True])
def test_show_more_reaches_older_bills_after_a_batch_without_detailed_bills(monkeypatch, stays_visible):
    pager = _Btn("Show more")
    pager.is_visible = lambda: stays_visible or len(pager.clicks) < 2
    pager.is_enabled = lambda: len(pager.clicks) < 2

    def click():
        if not pager.is_enabled():
            raise TimeoutError
        pager.clicks.append(1)

    pager.click = click
    page = _Page(btn=pager)
    page.wait_for_timeout = lambda ms: None
    bills = [_Btn("Aug 12, 2026 Download detailed bill PDF"),
             _Btn("Jun 12, 2026 Download detailed bill PDF")]
    details = _Btn()
    details.count = lambda: 1 if pager.is_enabled() else 2
    details.nth = bills.__getitem__
    monkeypatch.setattr(site, "_detailed_buttons", lambda page: details)

    unread = []
    docs = site.collect_download_docs(page, unread=unread)
    assert len(pager.clicks) == 2
    assert [doc.date_text for doc in docs] == ["2026-08-12", "2026-06-12"]
    assert not unread


@pytest.mark.parametrize("ready_after, complete", [(3000, True), (60_000, False)])
def test_show_more_waits_for_a_disabled_button_during_a_batch(monkeypatch, ready_after, complete):
    elapsed = 0

    def wait(ms):
        nonlocal elapsed
        elapsed += ms

    pager = _Btn("Show more")
    pager.is_visible = lambda: len(pager.clicks) < 2
    pager.is_enabled = lambda: not pager.clicks or elapsed >= ready_after
    pager.click = lambda: pager.clicks.append(elapsed)
    page = _Page(btn=pager)
    page.wait_for_timeout = wait
    bills = [_Btn("Aug 12, 2026 Download detailed bill PDF"),
             _Btn("Jun 12, 2026 Download detailed bill PDF")]
    details = _Btn()
    details.count = lambda: 1 if pager.is_visible() else 2
    details.nth = bills.__getitem__
    monkeypatch.setattr(site, "_detailed_buttons", lambda page: details)

    unread = []
    docs = site.collect_download_docs(page, unread=unread)
    if complete:
        assert len(docs) == 2
        assert pager.clicks[1] >= ready_after
        assert not unread
    else:
        assert len(docs) == 1
        assert pager.clicks == [0]
        assert unread == ["the list could not be expanded"]
