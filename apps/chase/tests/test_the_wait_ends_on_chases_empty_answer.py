"""The row wait ends on Chase's own empty answer (#256, after 0.74.0).

0.74.0 reads a card year before the card was opened as empty, on Chase's
own answer for that card and that year. id628 confirmed it and measured
that each such year still waited out the whole row timeout first, about
13 s a year and 90 s of a 3 min 21 s run, because the answer was looked at
only after the wait for rows gave up.

Now the wait also listens for that answer and ends once it has held for a
short settle time. Everything that tied the answer before still ties it,
and rows that are drawn still win. The timeout here is the real one, so a
wait that runs it out shows in the time a year takes. Every card, id, date
and PDF is invented.
"""
import logging
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import storage  # noqa: F401,E402  binds this provider's AppSpec
import chase_site as site  # noqa: E402
import test_a_card_year_chase_says_is_empty as base  # noqa: E402
from test_a_card_year_chase_says_is_empty import (  # noqa: E402
    EMPTY, FILTERS, YEARS, answer, docs_for_every_drawn, drawn, drive_statements,
    listed, proven, read_only, with_docs)

REAL_TIMEOUT_MS = 10000
# A wait that ended on the answer takes the settle time and a few polls.
QUICK = 5.0
ROUTE = "/dashboard/mydocs/documents/STATEMENTS"


@pytest.fixture(params=[None, "own"], ids=["address fixed", "address follows the card"])
def open_statements(monkeypatch, request):
    yield from drive_statements(monkeypatch, request.param)


@pytest.fixture
def open_newer(monkeypatch):
    """The page as Chase's newer route draws it, the address following
    each pressed card's id."""
    yield from drive_statements(monkeypatch, "own")


def real_timeout(monkeypatch, ms=REAL_TIMEOUT_MS):
    monkeypatch.setattr(site, "_PERSONAL_ROWS_TIMEOUT_MS", ms)


def timed_waits(monkeypatch, then=None):
    """{(card, year): seconds} of every row wait, and what each returned.
    then(page, card, year, got) runs after a wait, before the look ends."""
    times, real = {}, site._wait_for_personal_card_rows

    def timed(pg, account, year, *args, **kw):
        start = time.monotonic()
        got = real(pg, account, year, *args, **kw)
        times[(account, year)] = time.monotonic() - start
        if then is not None:
            then(pg, account, year, got)
        return got
    monkeypatch.setattr(site, "_wait_for_personal_card_rows", timed)
    return times


def said(caplog):
    return [r.getMessage() for r in caplog.records]


def no_timeout_line(caplog):
    assert not [line for line in said(caplog) if "no confirmed statement rows" in line]


def late_second_card():
    rows = {(0, y): 3 for y in YEARS}
    rows.update({(1, "2032"): 3, (1, "2031"): 2, (1, "2030"): 0})
    answers = docs_for_every_drawn(rows)
    answers[(base.IDS[1], FILTERS["2030"])] = answer(EMPTY)
    return rows, answers


def rows_drawn_late(page, card, year, ms):
    """Card's rows of year are drawn ms after the press that opens it,
    once, as a slow table would draw them."""
    page.evaluate("""([card, year, ms]) => {
      const header = [...document.querySelectorAll('button.card')]
        .find(h => h.textContent === card);
      const body = header.nextElementSibling.querySelector(`table[data-year="${year}"] tbody`);
      const rows = body.innerHTML;
      body.innerHTML = '';
      let drawn = false;
      header.addEventListener('click', () => {
        if (drawn || header.getAttribute('aria-expanded') !== 'true') return;
        drawn = true;
        setTimeout(() => { body.innerHTML = rows; }, ms);
      });
    }""", [card, year, ms])


# -- the wait id628 measured -------------------------------------------------------

def test_a_year_before_the_card_opened_ends_its_wait_on_chases_answer(
        open_statements, monkeypatch, caplog):
    """Card TWO's 2030 is proven empty as in 0.74.0, now well inside the
    timeout, and no timeout line is logged for it."""
    caplog.set_level(logging.DEBUG)
    real_timeout(monkeypatch)
    times = timed_waits(monkeypatch)
    rows, answers = late_second_card()
    page = open_statements(rows, answers)
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ()
    assert listed(got) == drawn(rows)
    assert proven(got) == ((base.CARDS[1], "2030"),)
    assert times[(base.CARDS[1], "2030")] < QUICK
    no_timeout_line(caplog)
    assert any("Chase's own list answer says" in line for line in said(caplog))
    read_only(page)
    base.no_secret_in(caplog)


def test_id628s_seven_empty_years_shape_waits_out_no_timeout(open_newer, monkeypatch, caplog):
    """Four cards, two opened late, three card years before a card."""
    caplog.set_level(logging.DEBUG)
    real_timeout(monkeypatch)
    times = timed_waits(monkeypatch)
    cards = ("EXAMPLE ONE (...0001)", "EXAMPLE TWO (...0002)",
             "EXAMPLE THREE (...0003)", "EXAMPLE FOUR (...0004)")
    ids = ("71000001", "71000002", "71000003", "71000004")
    monkeypatch.setattr(base, "CARDS", cards)
    monkeypatch.setattr(base, "IDS", ids)
    rows = {(i, y): 3 for i in (0, 1) for y in YEARS}
    rows.update({(2, "2032"): 3, (2, "2031"): 1, (2, "2030"): 0,
                 (3, "2032"): 2, (3, "2031"): 0, (3, "2030"): 0})
    answers = docs_for_every_drawn(rows)
    empty = ((2, "2030"), (3, "2031"), (3, "2030"))
    for i, y in empty:
        answers[(ids[i], FILTERS[y])] = answer(EMPTY)
    page = open_newer(rows, answers)
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ()
    assert listed(got) == drawn(rows)
    assert sorted(proven(got)) == sorted((cards[i], y) for i, y in empty)
    for i, y in empty:
        assert times[(cards[i], y)] < QUICK, (i, y)
    no_timeout_line(caplog)
    read_only(page)


# -- every safeguard still holds -------------------------------------------------------

@pytest.mark.parametrize("other", ["the address names another card",
                                   "the request names a card tied to another",
                                   "the answer is for another year"])
def test_rows_drawn_just_after_an_empty_answer_of_another_card_or_year_win(
        open_newer, monkeypatch, other):
    """Card TWO's 2031 rows draw 2 s after its press, past the settle time,
    and an empty answer that is not tied to card TWO and 2031 came first.
    The wait does not end on it, and the rows are read."""
    real_timeout(monkeypatch)
    rows = {(0, "2031"): 3, (1, "2031"): 2}
    answers = docs_for_every_drawn(rows)
    shape = {}
    if other == "the address names another card":
        answers[(base.IDS[1], FILTERS["2031"])] = answer(EMPTY)
        shape["address"] = {1: "#" + ROUTE + "/" + base.IDS[0]}
    elif other == "the request names a card tied to another":
        # Card TWO's press asks for card ONE's id, which card ONE's own
        # look already showed to be card ONE's, and Chase says it is empty.
        monkeypatch.setattr(base, "IDS", (base.IDS[0], base.IDS[0]))
        answers = {(base.IDS[0], FILTERS["2031"]): [answer(with_docs(3)), answer(EMPTY)]}
    else:
        answers = {(base.IDS[0], "CURRENT_YEAR"): answer(with_docs(3, "2031")),
                   (base.IDS[1], "CURRENT_YEAR"): answer(EMPTY)}
        shape["ignore_picker"] = True
    page = open_newer(rows, answers, **shape)
    rows_drawn_late(page, base.CARDS[1], "2031", 2000)
    got = base.in_2031(page)
    assert listed(got) == drawn(rows)
    assert got.passed_over == ()
    assert proven(got) == ()
    read_only(page)


def test_an_empty_answer_that_comes_after_the_rows_proves_nothing(open_newer, monkeypatch):
    """Card TWO's rows are drawn first and Chase's empty answer for card
    TWO and 2031 lands after them, inside the same look. The rows are read,
    and nothing is taken as empty."""
    real_timeout(monkeypatch)
    rows = {(0, "2031"): 3, (1, "2031"): 2}
    answers = docs_for_every_drawn(rows)
    answers[(base.IDS[1], FILTERS["2031"])] = answer(EMPTY, hold="manual")
    page = open_newer(rows, answers)
    rows_drawn_late(page, base.CARDS[1], "2031", 300)

    def then_answer(pg, account, year, got):
        if account == base.CARDS[1]:
            assert got
            page.chase.let_go()
            for _ in range(8):
                pg.wait_for_timeout(25)
    timed_waits(monkeypatch, then_answer)
    got = base.in_2031(page)
    assert listed(got) == drawn(rows)
    assert got.passed_over == ()
    assert proven(got) == ()
    read_only(page)


def test_a_card_with_no_statement_in_any_year_still_stops(open_newer, monkeypatch):
    """Its id is never shown, so the early end changes only how long the
    run takes to stop, never that it stops."""
    real_timeout(monkeypatch)
    times = timed_waits(monkeypatch)
    rows = {(0, y): 3 for y in YEARS}
    rows.update({(1, y): 0 for y in YEARS})
    answers = docs_for_every_drawn(rows)
    for y in YEARS:
        answers[(base.IDS[1], FILTERS[y])] = answer(EMPTY)
    page = open_newer(rows, answers)
    got = site.chase_collect_via_api(page)
    assert "statement rows" in got.passed_over
    assert proven(got) == ()
    assert listed(got) == drawn(rows)
    assert all(times[(base.CARDS[1], y)] < QUICK for y in YEARS)


@pytest.mark.parametrize("today", [(12, 31), (1, 1)])
def test_december_31_and_january_1_still_wait_and_stop(open_newer, monkeypatch, today):
    real_timeout(monkeypatch, 2000)
    monkeypatch.setattr(site, "_local_day", lambda: (int(YEARS[0]), *today))
    times = timed_waits(monkeypatch)
    rows, answers = late_second_card()
    page = open_newer(rows, answers)
    got = site.chase_collect_via_api(page)
    assert "statement rows" in got.passed_over
    assert proven(got) == ()
    assert times[(base.CARDS[1], "2030")] >= 2.0


def test_two_answers_in_one_look_still_wait_and_prove_nothing(open_newer, monkeypatch):
    """Case 9 of 0.73.0 with the real settle time."""
    real_timeout(monkeypatch, 3000)
    rows = {(0, "2031"): 0}
    answers = {(base.IDS[0], FILTERS["2031"]): [answer(EMPTY), answer(EMPTY)]}
    page = open_newer(rows, answers, extra={0: [base.IDS[0]]})
    got = base.in_2031(page)
    assert "statement rows" in got.passed_over
    assert proven(got) == ()


def test_an_answer_that_stops_holding_after_the_wait_leaves_the_year_not_read(
        open_newer, monkeypatch, caplog):
    """The page asks a second time between the wait's end and the last
    tie. The year is not read, and the log says why, not a timeout."""
    caplog.set_level(logging.DEBUG)
    real_timeout(monkeypatch, 3000)

    def ask_again(pg, account, year, _got):
        if account == base.CARDS[1] and year == "2030":
            pg.evaluate("ids => send(ids[1], '2030')", list(base.IDS))
            for _ in range(8):
                pg.wait_for_timeout(25)
    timed_waits(monkeypatch, ask_again)
    rows, answers = late_second_card()
    page = open_newer(rows, answers)
    got = site.chase_collect_via_api(page)
    assert "statement rows" in got.passed_over
    assert (base.CARDS[1], "2030") not in proven(got)
    lines = [line for line in said(caplog) if "no confirmed statement rows" in line]
    assert lines and all("no longer held" in line for line in lines)
    read_only(page)
