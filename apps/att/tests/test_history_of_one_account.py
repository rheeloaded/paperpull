"""The bill history is one account's, and only bill buttons date it (#287 review).

Two findings the #287 review left open. The history answers heard while the
history page loads were merged under the account in focus whatever account
each one named, and any button whose words carried a "Jul 23 - Aug 22"
period was dated as a bill, the first of them setting the year for all the
rest, so one stray period button at the top dated every bill a year out.
Every number, date and amount here is invented.
"""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds AT&T's AppSpec
import att_site as site

_TODAY = date(2026, 8, 30)


def _answer(number, ends):
    rows = [{"type": "Bill", "cycleStartDate": "", "cycleEndDate": end,
             "statementId": "ST%04d" % i, "invoiceIndex": str(i)} for i, end in enumerate(ends)]
    content = {"billFound": True, "historyList": rows}
    if number is not None:
        content["accountNumber"] = number
    return {"content": content}


def _collect(monkeypatch, bodies, buttons=()):
    """collect_download_docs with the history page's answers `bodies` and
    its buttons dated `buttons`, nothing else on the page."""
    def goto(page, capture=None, **kwargs):
        capture.extend(bodies)
        return True

    asked = []

    def from_buttons(page, today=None, *, unread=None):
        asked.append(True)
        return [{"date": iso, "hint": "", "start": ""} for iso in buttons]

    monkeypatch.setattr(site, "goto_history", goto)
    monkeypatch.setattr(site, "current_account_label", lambda page: "Wireless")
    monkeypatch.setattr(site, "_history_from_buttons", from_buttons)
    docs = site.collect_download_docs(object())
    return [d.date_text for d in docs], bool(asked)


def test_answers_that_name_two_accounts_are_not_merged_under_one(monkeypatch):
    bodies = [_answer("111122223333", ["07/22/2026", "06/22/2026"]),
              _answer("444455556666", ["07/14/2026", "06/14/2026"])]
    dates, buttons_read = _collect(monkeypatch, bodies, buttons=["2026-07-22"])
    assert buttons_read, "the buttons of the page showing are read instead"
    assert dates == ["2026-07-22"], dates


def test_two_answers_of_one_account_are_read_as_before(monkeypatch):
    # The tester's run heard the call twice. One account written with and
    # without spaces is one account.
    bodies = [_answer("111122223333", ["07/22/2026"]),
              _answer(" 1111 2222 3333 ", ["07/22/2026", "06/22/2026"])]
    dates, buttons_read = _collect(monkeypatch, bodies)
    assert not buttons_read
    assert dates == ["2026-07-22", "2026-06-22"], dates


def test_answers_that_name_no_account_are_read_as_before(monkeypatch):
    bodies = [_answer(None, ["07/22/2026"]), _answer("", ["06/22/2026"])]
    dates, _ = _collect(monkeypatch, bodies)
    assert dates == ["2026-07-22", "2026-06-22"], dates


STRAY = ["Promo\nSep 1 - Dec 31\nSave on fiber",
         "Bill\nJul 23 - Aug 22\n$1.00",
         "Bill\nJun 23 - Jul 22\n$1.00"]


def test_a_period_button_that_is_not_a_bill_dates_nothing():
    dated = site._date_texts(STRAY, _TODAY)
    assert [(i, iso) for i, _, iso in dated] == [(1, "2026-08-22"), (2, "2026-07-22")], dated


def test_only_bill_buttons_are_dated_on_a_page_read_whole():
    texts = [" ".join(t.split()) for t in STRAY]
    dated = site._date_texts(texts, _TODAY)
    assert [iso for _, _, iso in dated] == ["2026-08-22", "2026-07-22"], dated


class _Btn:
    def __init__(self, text):
        self._text = text
    def inner_text(self, timeout=0): return self._text


class _Loc:
    def __init__(self, items): self._items = items
    def count(self): return len(self._items)
    def nth(self, i): return self._items[i]
    def filter(self, has_text=None):
        return _Loc([b for b in self._items if has_text.search(b._text)])


class _HistoryPage:
    def __init__(self, texts):
        self.buttons = [_Btn(t) for t in texts]
    def get_by_role(self, role, name=None):
        return _Loc(self.buttons if role == "button" else [])


def test_discover_and_download_both_pass_over_the_stray_button():
    page = _HistoryPage(STRAY)
    listed = site._history_from_buttons(page, today=_TODAY)
    assert [b["date"] for b in listed] == ["2026-08-22", "2026-07-22"], listed
    el, text = site._bill_button_for(page, "2026-08-22", today=_TODAY)
    assert el is page.buttons[1] and text.startswith("Bill")
    assert site._bill_button_for(page, "2025-08-22", today=_TODAY) == (None, "")


class _PagerPage:
    """Buttons as the pager reads them, each one's words and state."""

    def __init__(self, texts):
        self.states = [{"text": t, "label": "", "off": False} for t in texts]

    def get_by_role(self, role, name=None):
        page = self

        class _All:
            def element_handles(self):
                return list(range(len(page.states)))
        return _All()

    def evaluate(self, js, handles):
        return [self.states[h] for h in handles]


def test_a_period_button_below_the_bills_does_not_hide_next():
    page = _PagerPage(["Bill Jul 23 - Aug 22 $1.00", "Bill Jun 23 - Jul 22 $1.00",
                       "Prev", "Next", "Promo Sep 1 - Dec 31 Save on fiber"])
    handle, word, _ = site._next_beside_list(page)
    assert (handle, word) == (3, "found")


@pytest.mark.parametrize("mode", ["discover", "pilot", "all"])
def test_discovery_stops_with_a_partial_list(tmp_path, monkeypatch, mode):
    from unittest.mock import Mock

    import att_docs
    from paperpull_core import listing, testkit

    page = _HistoryPage(STRAY[1:])
    page.buttons[1].inner_text = Mock(side_effect=TimeoutError)
    app = testkit.receipt_app(att_docs, tmp_path, default_start_date="")
    app.page = lambda: page
    app.check_session = lambda page: None
    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    monkeypatch.setattr(site, "goto_history", lambda page, capture, **kwargs: True)
    monkeypatch.setattr(site, "current_account_label", lambda page: "Wireless")

    testkit.check_partial_listing(app, mode)
    assert len(app.discovery.data) == 1
    assert listing.last(app) == listing.STOPPED


@pytest.mark.parametrize("failure", ["next", "service unavailable", "unreadable response",
                                     "failed request", "service error with bills",
                                     "navigation timeout", "unreadable pager"])
def test_an_unread_history_page_keeps_older_records(tmp_path, monkeypatch, failure):
    from unittest.mock import Mock
    import att_docs
    from paperpull_core import testkit

    buttons = ["Bill Jul 23 - Aug 22 $1.00", "Bill Jun 23 - Jul 22 $1.00"]
    page = _HistoryPage(buttons)
    pager = _PagerPage(buttons + (["Prev", "Next"] if failure == "next" else []))
    app = testkit.receipt_app(att_docs, tmp_path, default_start_date="")
    app.page = lambda: page
    app.check_session = lambda page: None
    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    page.url = site.HISTORY_URL
    listeners = {}
    page.on = listeners.__setitem__
    page.remove_listener = Mock()
    page.wait_for_timeout = Mock()
    response = Mock(url="https://www.att.com/msapi/webbillexpms/v1/billandpaymenthistory",
                    status=503 if failure.startswith("service") else 200)
    response.json.return_value = {}
    if failure == "unreadable response":
        response.json.side_effect = ValueError
    if failure == "service error with bills":
        response.json.return_value = _answer(None, ["04/22/2026"])
    event = "requestfailed" if failure == "failed request" else "response"
    page.goto = lambda *args, **kwargs: listeners.get(event, lambda _: None)(response)
    if failure == "navigation timeout":
        page.goto = Mock(side_effect=TimeoutError)
    if failure == "unreadable pager":
        pager.evaluate = Mock(side_effect=TimeoutError)
    monkeypatch.setattr(site, "dismiss_overlay", lambda page: None)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "current_account_label", lambda page: "Wireless")
    find_next = site._next_beside_list
    monkeypatch.setattr(site, "_next_beside_list", lambda page: find_next(pager))
    app._record_rawdoc(site.RawDoc(title="Monthly Statement", date_text="2020-01-22",
                                  account="Wireless"), site.BILLING_URL)
    [older] = app.discovery.data

    testkit.check_partial_listing(app, "pilot")
    assert older in app.discovery.data
    if failure == "service error with bills":
        assert {r["date"] for r in app.discovery.data.values()} == {"2020-01-22", "2026-04-22"}
    else:
        assert len(app.discovery.data) == len(buttons) + 1


def test_a_billing_center_bill_cannot_complete_an_unopened_history(monkeypatch):
    from unittest.mock import Mock

    control = Mock()
    control.get_attribute.side_effect = lambda name: "View bill June 22, 2026" if name == "aria-label" else ""
    monkeypatch.setattr(site, "goto_history", lambda *args, **kwargs: False)
    monkeypatch.setattr(site, "current_account_label", lambda page: "Wireless")
    monkeypatch.setattr(site, "expand_all", lambda page: True)
    monkeypatch.setattr(site, "scroll_full_page", lambda page: None)
    monkeypatch.setattr(site, "_bill_controls", lambda page: _Loc([control]))

    unread = []
    docs = site.collect_download_docs(object(), unread=unread)
    assert [d.date_text for d in docs] == ["2026-06-22"]
    assert unread


def test_a_redirect_to_a_readable_history_response_finishes_the_list(monkeypatch):
    from unittest.mock import Mock

    url = "https://www.att.com/msapi/webbillexpms/v1/billandpaymenthistory"
    redirect = Mock(url=url, status=302)
    redirect.json.side_effect = ValueError
    response = Mock(url=url + "?history=full", status=200)
    response.json.return_value = _answer(None, ["07/22/2026", "06/22/2026"])
    page = Mock(url=site.HISTORY_URL)
    listeners = {}
    page.on.side_effect = listeners.__setitem__

    def goto(*args, **kwargs):
        listeners["response"](redirect)
        listeners["response"](response)

    page.goto.side_effect = goto
    monkeypatch.setattr(site, "dismiss_overlay", lambda page: None)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "current_account_label", lambda page: "Wireless")

    unread = []
    docs = site.collect_download_docs(page, unread=unread)
    assert [doc.date_text for doc in docs] == ["2026-07-22", "2026-06-22"]
    assert not unread
    redirect.json.assert_not_called()


def test_an_empty_history_response_finishes_the_list(tmp_path, monkeypatch):
    from unittest.mock import Mock

    import att_docs
    from paperpull_core import listing, testkit

    page = _HistoryPage([])
    page.url = site.HISTORY_URL
    listeners = {}
    page.on = listeners.__setitem__
    page.remove_listener = lambda event, callback: listeners.pop(event)
    page.wait_for_timeout = lambda ms: None
    response = Mock(url="https://www.att.com/msapi/webbillexpms/v1/billandpaymenthistory",
                    status=204)
    response.json.side_effect = ValueError
    page.goto = lambda *args, **kwargs: listeners["response"](response)
    app = testkit.receipt_app(att_docs, tmp_path, default_start_date="")
    app.page = lambda: page
    app.check_session = lambda page: None
    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    monkeypatch.setattr(site, "dismiss_overlay", lambda page: None)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "current_account_label", lambda page: "Wireless")
    monkeypatch.setattr(site, "_next_beside_list", lambda page: (None, "no bill list", []))
    monkeypatch.setattr(site, "_bill_controls", lambda page: _Loc([]))

    assert app.cmd_discover(quiet=True) == 0
    assert listing.last(app) == listing.COMPLETE
    response.json.assert_not_called()
