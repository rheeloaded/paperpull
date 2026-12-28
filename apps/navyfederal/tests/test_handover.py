"""Where the site layer stops and the interceptor takes over.

Navy Federal is the awkward one. The PDF arrives as a blob a tab minted
for itself, an inactivity modal can appear while that tab opens,
and a full archive is hundreds of statements so every tab left behind
is a tab left behind three hundred times.

The old code handled all of that by hand, including sweeping away blob
tabs from earlier statements before it clicked, because otherwise it
read the previous statement's blob as this one. These pin down that the
handover keeps every one of those properties.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import navyfederal_site as site
from paperpull_core import delivery


class _Btn:
    def __init__(self, n=1):
        self.n, self.clicks = n, []
        self.first = self

    def count(self):
        return self.n

    def nth(self, i):
        return self

    def locator(self, sel):
        return self

    def filter(self, **kw):
        return self

    def click(self, **kw):
        self.clicks.append(1)


class _Page:
    def __init__(self, btn=None):
        self.url = "https://www.navyfederal.org/statements"
        self._btn = btn if btn is not None else _Btn()
        self.waits = 0

    def locator(self, sel):
        return self._btn

    def wait_for_timeout(self, ms):
        self.waits += 1

    def get_by_role(self, *a, **k):
        return _Btn(n=0)


def ready(monkeypatch, btn=None):
    monkeypatch.setattr(site, "expand_only", lambda p, a: True)
    monkeypatch.setattr(site, "_stop_for_session_prompt", lambda p: None)
    monkeypatch.setattr(site, "year_select", lambda p: (None, []))
    return _Page(btn)


def test_the_route_hands_over_and_does_not_click(monkeypatch):
    btn = _Btn()
    req = site.statement_request(ready(monkeypatch, btn), "Checking", "2026-07-24")
    assert req is not None
    assert btn.clicks == [], "the route clicked instead of handing over"
    req.trigger()
    assert btn.clicks == [1]


def test_the_modal_stops_the_run_while_the_blob_tab_opens(monkeypatch):
    """The inactivity modal can appear while the tab is opening and delay
    it. The run looks for it on every poll, and stops there with nothing
    on it pressed, rather than wait for a tab that will not come."""
    monkeypatch.setattr(site, "expand_only", lambda p, a: True)
    monkeypatch.setattr(site, "year_select", lambda p: (None, []))
    page, keep = _Page(), _Btn(n=0)
    keep.is_visible = lambda: True
    page.get_by_role = lambda role, name=None: keep
    req = site.statement_request(page, "Checking", "2026-07-24")
    req.while_waiting()
    keep.n = 1
    with pytest.raises(SystemExit):
        req.while_waiting()
    assert keep.clicks == []


def test_the_blob_tab_is_closed_once_it_is_read(monkeypatch):
    """Three hundred statements is three hundred tabs otherwise."""
    req = site.statement_request(ready(monkeypatch), "Checking", "2026-07-24")
    assert req.close_new_tabs is True


def test_the_hint_says_this_provider_answers_in_a_tab(monkeypatch):
    req = site.statement_request(ready(monkeypatch), "Checking", "2026-07-24")
    assert req.hints == (delivery.TAB,)
    assert delivery._order(req.hints)[0] == delivery.TAB
    # A hint reorders and never restricts, so a Navy Federal that starts
    # firing an ordinary download still works.
    assert set(delivery._order(req.hints)) == {
        delivery.DOWNLOAD, delivery.RESPONSE, delivery.TAB, delivery.FOLDER}


def test_the_statement_is_checked_against_the_same_facts_as_its_rivals(
        monkeypatch):
    """The rivals carry the account, from identity_for. The statement
    being asked for carried only its date, which it shares with every
    account billed that day, so a neighbor's account name outweighed it
    and a correct statement was refused and deleted with refusal on."""
    req = site.statement_request(ready(monkeypatch), "Checking", "2026-07-24")

    class Doc:
        account, date = "Checking", "2026-07-24"
    assert req.expect == site.identity_for(Doc())
    assert req.expect.label == "Checking"


def test_a_checking_statement_that_mentions_a_card_is_not_refused(
        monkeypatch, tmp_path):
    """The case both reviews reproduced. Checking and a Visa both billed
    on the 24th, and the Checking statement names the Visa it paid."""
    from paperpull_core import identity

    req = site.statement_request(ready(monkeypatch), "Checking", "2026-07-24")

    class Row:
        def __init__(self, account, date):
            self.account, self.date = account, date
    rows = [site.identity_for(Row(a, d)) for a, d in (
        ("Checking", "2026-07-24"), ("Visa Signature", "2026-06-24"),
        ("Visa Signature", "2026-07-24"), ("Checking", "2026-06-24"))]
    text = ("EveryDay Checking statement 07/24/2026. Payment to Visa "
            "Signature 120.00")
    pdf = tmp_path / "s.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    rivals = identity.rivals_for(rows, 0)
    verdict = identity.distinguish(pdf, req.expect, rivals, text=text)
    assert verdict.outcome != identity.REFUSED
    # and it is the account that decided it, since a date-only check of
    # the same text against the same rows refuses
    dated = identity.Identity(date="2026-07-24")
    assert identity.distinguish(pdf, dated, rivals,
                                text=text).outcome == identity.REFUSED


def test_a_row_that_is_not_there_hands_over_nothing(monkeypatch):
    assert site.statement_request(ready(monkeypatch, _Btn(n=0)),
                                  "Checking", "2026-07-24") is None


def test_sweeping_stale_blob_tabs_is_no_longer_this_apps_job(monkeypatch):
    """The old code closed leftover blob tabs before clicking, or it
    read the previous statement's blob as this one. The interceptor
    collects only tabs opened after it starts listening, so the sweep
    became unnecessary rather than being dropped."""
    import inspect

    source = inspect.getsource(site.statement_request)
    assert "close()" not in source
    assert "blob:" not in source


def test_the_hand_rolled_blob_reader_is_gone(monkeypatch):
    """Reading a blob now happens in capture.fetch_as_b64, which is the
    same trick in one place rather than eleven."""
    assert not hasattr(site, "_NFCU_BLOB_FETCH")


def test_the_refusal_is_off_and_the_config_says_why():
    """On, off, and on again, each time for a measured reason. Eight
    dates here carry a statement per account, so the date places none of
    them. The account name does, once the check compares rows."""
    import json

    cfg = json.load(open(Path(__file__).resolve().parents[1]
                         / "config.example.json", encoding="utf-8-sig"))
    assert cfg["refuse_wrong_documents"] is True
    why = " ".join(v for k, v in cfg.items() if k.startswith("//refuse"))
    assert "account" in why
    assert "303 of 372" in why, "the measurement that turned it on is not recorded"
