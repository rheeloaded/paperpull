"""Which period a whole list covered, and the Resume that compares it (#378).

ING's Postbox opens at one year and its holder can choose ten. A list read
whole at one year is not the whole list once the holder has applied ten, so
last-listing.json keeps the period and Resume reads the lists again when ING
shows another. The period is only read. The made-up tab here has nothing to
press or choose with, so a run that tried would fail.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ing_site as site
from paperpull_core.run_reporting import ListNotRead
from test_a_run_against_the_postfach import home, statement  # noqa: F401

NOTE = "last-listing.json"
AGAIN = "read again first"
ONE = ("MONATE12", "1 Jahr", True)
TEN = ("MONATE120", "max. Zeitraum (10 Jahre)", True)


def period(home):
    return home.store(NOTE).get("period")


def everything_saved(home, ten=False):
    """A Run All that read both lists whole at one period, and saved it all."""
    home.bank.apply_filter = ten
    home.bank.lists["postbox"] = [statement("P1", 1)]
    code, said = home.run_all()
    assert code == 0 and home.listed_whole(), said
    assert period(home) == ("ten_years" if ten else "one_year")
    assert home.on_disk() == ["P1"]


def holder_applies_ten_years(home):
    """In ING's own page, which then lists an older document too."""
    home.bank.apply_filter = True
    home.bank.apply_maximum()
    home.bank.lists["postbox"].append(statement("OLD", 1, 2019))


# -- what a whole listing notes --------------------------------------------------

@pytest.mark.parametrize("ten,noted", [(False, "one_year"), (True, "ten_years")])
def test_a_whole_listing_notes_its_period(home, ten, noted):
    home.bank.apply_filter = ten
    home.bank.lists["postbox"] = [statement("P1", 1)]
    assert home.run("--discover")[0] == 0
    assert home.listed_whole() and period(home) == noted


def test_a_postbox_that_opens_at_ten_years_is_noted_so_with_no_filter(home):
    home.bank.apply_filter = False
    home.bank.opens_at = TEN[:2]
    assert home.run("--discover")[0] == 0
    assert period(home) == "ten_years"


def test_lists_read_at_two_periods_are_noted_as_unknown(home, monkeypatch):
    refresh = site._manual_refresh

    def only_the_postbox(page, tab, source, **kw):
        page.apply_filter = source == "postbox"
        return refresh(page, tab, source, **kw)
    monkeypatch.setattr(site, "_manual_refresh", only_the_postbox)
    assert home.run("--discover")[0] == 0
    assert home.listed_whole() and period(home) == "unknown"


@pytest.mark.parametrize("shown", [
    None, [], "MONATE12", {}, {"value": "MONATE12", "label": "1 Jahr"},
    {"value": "MONATE12", "label": "1 Jahr", "loaded": 1},
    {"value": 12, "label": "1 Jahr", "loaded": True},
    {"value": "MONATE3", "label": "3 Monate", "loaded": True},
    {"value": "", "label": "Freier Zeitraum", "loaded": True},
    {"value": "MONATE12", "label": "max. Zeitraum (10 Jahre)", "loaded": True},
    RuntimeError("the page is gone"),
], ids=str)
def test_a_period_not_read_with_certainty_is_unknown(shown):
    class Tab:
        def evaluate(self, *_a):
            if isinstance(shown, Exception):
                raise shown
            return shown
    assert site.period_shown(Tab()) == site.UNKNOWN_PERIOD
    assert site.period_shown(Tab(), just_loaded=True) == site.UNKNOWN_PERIOD


@pytest.mark.parametrize("choice,opened,standing", [
    (ONE, "one_year", "one_year"),
    (TEN, "ten_years", "ten_years"),
    # Chosen since the page came, which alone never says what the rows of a
    # list just opened cover.
    (TEN[:2] + (False,), "unknown", "ten_years"),
    (ONE[:2] + (False,), "unknown", "unknown"),
    # Either the value or the words may be ones this app has not seen.
    (("other", "  1  Jahr ", True), "one_year", "one_year"),
    (("MONATE120", "zehn Jahre", True), "ten_years", "ten_years"),
])
def test_what_the_control_says_of_a_list_just_opened_and_of_one_standing(choice, opened, standing):
    class Tab:
        def evaluate(self, *_a):
            return dict(zip(("value", "label", "loaded"), choice))
    assert site.period_shown(Tab(), just_loaded=True) == opened
    assert site.period_shown(Tab()) == standing


# -- what Resume does with it ----------------------------------------------------

def test_resume_reads_the_lists_again_once_the_holder_applied_ten_years(home):
    everything_saved(home)
    holder_applies_ten_years(home)
    code, said = home.run("--resume")
    assert code == 0 and AGAIN in said, said
    assert home.on_disk() == ["OLD", "P1"] and home.bank.fetched == ["OLD"]
    assert "may be missing" not in said
    assert home.listed_whole() and period(home) == "ten_years"


def test_ten_years_not_applied_again_on_resume_is_said(home):
    """The lists open at one year again, and nobody applies the filter."""
    everything_saved(home)
    home.bank.apply_maximum()
    code, said = home.run("--resume")
    assert code == 0 and "apply ten years when asked" in said, said
    assert "older documents may be missing" in said
    assert home.listed_whole() and period(home) == "one_year"


def one_left_pending(home, ten=False):
    """A Run All that read both lists whole at one period and saved one of
    two documents."""
    home.bank.apply_filter = ten
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2)]
    code, said = home.run_all("--max-docs", "1")
    assert code == 0 and home.listed_whole(), said
    assert period(home) == ("ten_years" if ten else "one_year")
    assert len(home.on_disk()) == 1


@pytest.mark.parametrize("ten", [False, True], ids=["one-year", "ten-years"])
def test_ten_years_not_applied_again_is_said_with_a_document_pending(home, ten):
    """Whichever period the last whole list covered."""
    one_left_pending(home, ten)
    home.bank.apply_filter = False
    home.bank.apply_maximum()
    code, said = home.run("--resume")
    assert code == 0 and "apply ten years when asked" in said, said
    assert "older documents may be missing" in said
    assert home.on_disk() == ["P1", "P2"]
    assert home.listed_whole() and period(home) == "one_year"


def test_ten_years_applied_again_with_a_document_pending_warns_of_nothing(home):
    one_left_pending(home)
    holder_applies_ten_years(home)
    code, said = home.run("--resume")
    assert code == 0 and "apply ten years when asked" in said, said
    assert "may be missing" not in said
    assert home.on_disk() == ["OLD", "P1", "P2"]
    assert home.listed_whole() and period(home) == "ten_years"


def test_resume_reads_the_lists_again_when_ing_is_back_at_one_year(home):
    everything_saved(home, ten=True)
    home.bank.apply_filter = False
    home.bank.reset_period()
    code, said = home.run("--resume")
    assert code == 0 and AGAIN in said, said
    assert period(home) == "one_year" and home.on_disk() == ["P1"]


@pytest.mark.parametrize("noted", [None, "unknown", 10], ids=str)
def test_resume_reads_the_lists_again_when_the_noted_period_is_not_known(home, noted):
    """A note from before the period was kept, among them."""
    everything_saved(home)
    note = home.store(NOTE)
    del note["period"]
    if noted is not None:
        note["period"] = noted
    (home.out / NOTE).write_text(json.dumps(note), encoding="utf-8")
    code, said = home.run("--resume")
    assert code == 0 and AGAIN in said and home.bank.looked, said
    assert period(home) == "one_year"


def test_resume_reads_the_lists_again_when_ing_shows_no_period(home):
    everything_saved(home)
    home.bank.period = None
    _code, said = home.run("--resume")
    assert AGAIN in said and home.bank.looked


@pytest.mark.parametrize("ten", [False, True], ids=["one-year", "ten-years"])
def test_resume_at_the_same_period_reads_no_list(home, ten):
    everything_saved(home, ten)
    note = home.store(NOTE)
    code, said = home.run("--resume")
    assert code == 0 and "everything in scope is complete" in said, said
    assert AGAIN not in said
    assert home.bank.looked == home.bank.gotos == home.bank.fetched == []
    assert home.store(NOTE) == note


def a_listing_that_stops(home):
    home.bank.pager.add("postbox")
    assert home.run("--discover")[0] == 1
    home.bank.pager.clear()
    assert not home.listed_whole()
    assert period(home) == "one_year", "the last whole list's period was lost"


def test_a_period_changed_around_a_listing_that_stopped_is_not_missed(home):
    everything_saved(home)
    a_listing_that_stops(home)
    holder_applies_ten_years(home)
    code, said = home.run("--resume")
    assert code == 0 and home.stopped is None and AGAIN in said, said
    assert home.on_disk() == ["OLD", "P1"]
    assert home.listed_whole() and period(home) == "ten_years"


def test_a_first_listing_that_stopped_leaves_no_period_to_trust(home):
    home.bank.apply_filter = False
    home.bank.lists["postbox"] = [statement("P1", 1)]
    assert home.run_all("--year", "2026")[0] == 0
    home.bank.pager.add("postbox")
    assert home.run("--discover")[0] == 1
    home.bank.pager.clear()
    assert period(home) is None
    code, said = home.run("--resume")
    assert code == 0 and AGAIN in said and period(home) == "one_year", said


def test_a_listing_that_stopped_at_the_same_period_ends_resume_as_before(home):
    everything_saved(home)
    a_listing_that_stops(home)
    _code, said = home.run("--resume")
    assert isinstance(home.stopped, ListNotRead)
    assert AGAIN not in said and home.bank.looked == []
    assert said.count("The last run stopped before it read") == 1


def test_a_run_of_one_year_keeps_the_whole_lists_period(home):
    everything_saved(home)
    home.bank.apply_filter = True
    assert home.run("--discover", "--year", "2026")[0] == 0
    assert home.listed_whole() and period(home) == "one_year"


def test_a_signed_out_resume_leaves_the_note_as_it_was(home):
    everything_saved(home)
    note = home.store(NOTE)
    home.bank.password = True
    code, said = home.run("--resume")
    assert home.stopped is not None and code == 0
    assert "signed you out" in said and "complete" not in said
    assert home.store(NOTE) == note and home.listed_whole()


# -- the real control -------------------------------------------------------------

PAGE = """<form method="post" action="/app/postbox/postbox">
<select name="erweiterterFilter:zeitraum:zeitraum" onchange="window.acted = 1">
<option value="MONATE3">3 Monate</option><option value="MONATE12" %s>
 1 Jahr </option><option value="MONATE120" %s>max. Zeitraum (10 Jahre)</option></select>
<button>Filter anwenden</button></form>"""


def test_the_period_is_read_from_a_real_control_and_changes_nothing():
    pw = pytest.importorskip("playwright.sync_api")
    name = site._PERIOD_FIELD
    with pw.sync_playwright() as driver:
        browser = driver.chromium.launch(headless=True, args=[
            "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND"])
        page = browser.new_page()
        asked = []
        page.on("request", lambda r: asked.append(r.url))

        def reads():
            before = page.content(), page.evaluate("n => document.getElementsByName(n)[0]?.value", name)
            got = site.period_shown(page, just_loaded=True), site.period_shown(page)
            assert (page.content(), page.evaluate(
                "n => document.getElementsByName(n)[0]?.value", name)) == before
            assert page.evaluate("window.acted") is None
            return got
        page.set_content(PAGE % ("selected", ""))
        assert reads() == ("one_year", "one_year")
        # The holder's own choice, set without the page's change handler.
        page.evaluate("n => { document.getElementsByName(n)[0].selectedIndex = 2 }", name)
        assert reads() == ("unknown", "ten_years")
        page.set_content(PAGE % ("", "selected"))
        assert reads() == ("ten_years", "ten_years")
        page.evaluate("n => { document.getElementsByName(n)[0].selectedIndex = 1 }", name)
        assert reads() == ("unknown", "unknown")
        page.set_content(PAGE % ("", ""))
        assert reads() == ("unknown", "unknown")      # three months, the first
        page.set_content(PAGE % ("selected", "") * 2)
        assert reads() == ("unknown", "unknown")
        page.set_content("<p>no control</p>")
        assert reads() == ("unknown", "unknown")
        assert asked == []
        browser.close()
