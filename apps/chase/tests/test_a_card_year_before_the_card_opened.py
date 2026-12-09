"""A card year before the card was opened, on Chase's newer route (#256, #124).

0.73.0 reads a card year with no statement as read and empty when Chase's
own answer to the page's request for that card and year says it holds no
document. On the newer statements route that never held, for anyone. When
a card is pressed the page's address moves to the same route ending in
that card's id, and the look took any move of the address for a page that
had left, so it threw every answer away. Measured live on 2026-12-06, in
every look the address moved only in its last segment, to exactly the id
the look's one request named.

Now a look whose address moved that way, and only that way, is tied as
before. Any other move still leaves the year not read. Every card, id,
date and PDF is invented.
"""
import json
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import storage  # noqa: F401,E402  binds this provider's AppSpec
import chase_site as site  # noqa: E402
import test_a_card_year_chase_says_is_empty as base  # noqa: E402
from test_a_card_year_chase_says_is_empty import (  # noqa: E402,F401
    EMPTY, FILTERS, PERSONAL, YEARS, answer, docs_for_every_drawn, drawn,
    drive_statements, failures, listed, no_secret_in, proven, read_only)
from paperpull_core import listing  # noqa: E402

# The app built on the page, as a fixture.
make_app = base.make_app

ROUTE = "/dashboard/mydocs/documents/STATEMENTS"


@pytest.fixture
def open_statements(monkeypatch):
    """The page of the 0.73.0 cases, once, each case saying where the
    address goes."""
    yield from drive_statements(monkeypatch, None)


def at_card(card_id):
    return "#" + ROUTE + "/" + card_id


def late_second_card():
    """Card ONE with rows in every year, card TWO opened in 2031, so 2030
    is before it and Chase answers it empty."""
    rows = {(0, y): 3 for y in YEARS}
    rows.update({(1, "2032"): 3, (1, "2031"): 2, (1, "2030"): 0})
    answers = docs_for_every_drawn(rows)
    answers[(base.IDS[1], FILTERS["2030"])] = answer(EMPTY)
    return rows, answers


# -- the bug ---------------------------------------------------------------------

@pytest.mark.parametrize("start", ["no id", "another card's id", "its own id"])
def test_a_year_before_the_card_opened_is_read_empty_as_the_address_follows_the_card(
        open_statements, caplog, start):
    """The address moves to each pressed card's id. Card TWO's year before
    it opened is proven empty, and the list is whole."""
    caplog.set_level(logging.DEBUG)
    at = {"no id": PERSONAL, "another card's id": at_card(base.IDS[0]),
          "its own id": at_card(base.IDS[1])}[start]
    rows, answers = late_second_card()
    page = open_statements(rows, answers, at=at, address="own")
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ()
    assert listed(got) == drawn(rows)
    assert proven(got) == ((base.CARDS[1], "2030"),)
    read_only(page)
    no_secret_in(caplog)


def four_cards(monkeypatch):
    """id628's login. Cards A and B have statements in every year, card C
    was opened in 2031, card D in 2032, so C's 2030 and D's 2031 and 2030
    are years before the card."""
    cards = ("EXAMPLE ONE (...0001)", "EXAMPLE TWO (...0002)",
             "EXAMPLE THREE (...0003)", "EXAMPLE FOUR (...0004)")
    ids = ("71000001", "71000002", "71000003", "71000004")
    monkeypatch.setattr(base, "CARDS", cards)
    monkeypatch.setattr(base, "IDS", ids)
    rows = {(i, y): 3 for i in (0, 1) for y in YEARS}
    rows.update({(2, "2032"): 3, (2, "2031"): 1, (2, "2030"): 0,
                 (3, "2032"): 2, (3, "2031"): 0, (3, "2030"): 0})
    answers = docs_for_every_drawn(rows)
    for i, y in ((2, "2030"), (3, "2031"), (3, "2030")):
        answers[(ids[i], FILTERS[y])] = answer(EMPTY)
    return rows, answers


def test_id628s_login_of_two_cards_opened_late_is_read_whole(open_statements, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    rows, answers = four_cards(monkeypatch)
    monkeypatch.setattr(base, "SECRETS", base.SECRETS + base.IDS[2:] + ("0003", "0004"))
    page = open_statements(rows, answers, address="own")
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ()
    assert listed(got) == drawn(rows)
    assert sorted(proven(got)) == sorted([(base.CARDS[2], "2030"), (base.CARDS[3], "2031"),
                                          (base.CARDS[3], "2030")])
    read_only(page)
    no_secret_in(caplog)


def five_years(monkeypatch):
    years = ("2032", "2031", "2030", "2029", "2028")
    monkeypatch.setattr(base, "YEARS", years)
    monkeypatch.setattr(base, "FILTERS", {y: "CURRENT_YEAR" + (f"_MINUS_{i}" if i else "")
                                          for i, y in enumerate(years)})
    return years


def three_cards(monkeypatch):
    cards = ("EXAMPLE ONE (...0001)", "EXAMPLE TWO (...0002)", "EXAMPLE THREE (...0003)")
    monkeypatch.setattr(base, "CARDS", cards)
    monkeypatch.setattr(base, "IDS", ("71000001", "71000002", "71000003"))
    return cards


def rows_and_answers(rows):
    answers = docs_for_every_drawn(rows)
    for (i, y), n in rows.items():
        if not n:
            answers[(base.IDS[i], base.FILTERS[y])] = answer(EMPTY)
    return answers


def test_crazyhorse90210s_login_of_cards_opened_in_the_range_is_read_whole(
        open_statements, monkeypatch):
    """Plan 39. Card TWO opened in 2030, card THREE in 2031, over five years."""
    years = five_years(monkeypatch)
    cards = three_cards(monkeypatch)
    rows = {(0, y): 3 for y in years}
    rows.update(dict(zip([(1, y) for y in years], (3, 3, 1, 0, 0))))
    rows.update(dict(zip([(2, y) for y in years], (3, 2, 0, 0, 0))))
    page = open_statements(rows, rows_and_answers(rows), address="own")
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ()
    assert listed(got) == drawn(rows)
    assert sorted(proven(got)) == sorted([(cards[1], "2029"), (cards[1], "2028"),
                                          (cards[2], "2030"), (cards[2], "2029"),
                                          (cards[2], "2028")])
    read_only(page)


def test_a_card_never_shown_still_stops_the_list(open_statements, monkeypatch):
    """Plan 41. A card with no row in any year never shows its id, so its
    empty years are withdrawn, while the other cards' stand."""
    cards = ("EXAMPLE ONE (...0001)", "EXAMPLE TWO (...0002)", "EXAMPLE THREE (...0003)")
    monkeypatch.setattr(base, "CARDS", cards)
    monkeypatch.setattr(base, "IDS", ("71000001", "71000002", "71000003"))
    rows = {(0, y): 3 for y in YEARS}
    rows.update({(1, "2032"): 3, (1, "2031"): 0, (1, "2030"): 0})
    rows.update({(2, y): 0 for y in YEARS})
    page = open_statements(rows, rows_and_answers(rows), address="own")
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ("statement rows",)
    assert sorted(proven(got)) == sorted([(cards[1], "2031"), (cards[1], "2030")])


def test_an_address_naming_the_wrong_card_for_a_whole_walk_proves_nothing(
        open_statements, monkeypatch):
    """Plan 44. Every press of card THREE moves the address to card FOUR's
    id and back, so no look of either card ties."""
    rows, answers = four_cards(monkeypatch)
    ids = base.IDS
    page = open_statements(rows, answers, address={0: ROUTE + "/" + ids[0], 1: ROUTE + "/" + ids[1],
                                                   2: ROUTE + "/" + ids[3], 3: ROUTE + "/" + ids[2]})
    got = site.chase_collect_via_api(page)
    assert got.passed_over == ("statement rows",)
    assert not [card for card, _y in proven(got) if card in base.CARDS[2:]]
    read_only(page)


def test_run_all_of_such_a_login_takes_every_row_once_and_resume_has_nothing(
        open_statements, make_app, tmp_path, monkeypatch, capsys):
    """Plan 50."""
    rows, answers = four_cards(monkeypatch)
    page = open_statements(rows, answers, address="own")
    app = make_app(page, "--all")
    app.cmd_run("all")
    assert listing.last(app) == listing.COMPLETE
    assert not failures(tmp_path)
    assert page.evaluate("window.downloads") == len(drawn(rows))
    capsys.readouterr()
    make_app(page, "--resume").cmd_resume()
    assert page.evaluate("window.downloads") == len(drawn(rows))
    assert "Nothing to resume" in capsys.readouterr().out


def test_discover_of_such_a_login_notes_the_list_whole(open_statements, make_app, tmp_path):
    page = open_statements(*late_second_card(), address="own")
    app = make_app(page, "--discover")
    app.cmd_discover()
    assert listing.last(app) == listing.COMPLETE
    assert not failures(tmp_path)
    assert len(app.discovery.data) == len(drawn(late_second_card()[0]))
    read_only(page)


# -- a move that is not to the pressed card's own address ---------------------------

@pytest.mark.parametrize("fragment", [
    ROUTE + "/71000001",                       # the other card's id
    "/dashboard/overview",                     # another route
    ROUTE + "/71000002/more",                  # deeper than one segment
    ROUTE + "/71000002/",                      # a trailing slash
    ROUTE + "/71000002?documentType=TAX",      # another tab of the center
    ROUTE + "/71000002?x=1",                   # a query that was not there
    "/dashboard/documents/myDocs/index",       # the older center
    ROUTE + "X/71000002",                      # a lookalike route
    "/dashboard/mydocs/documents/TAX/71000002",  # another tab by its path
], ids=["held on another id", "other route", "held deeper", "held with a trailing slash",
        "tax tab", "held with a query", "older center", "lookalike", "tax path"])
def test_a_move_anywhere_else_leaves_the_year_not_read(open_statements, caplog, fragment):
    """Only card TWO's press moves the address, so from the second year on
    its looks start and end on the same address. The cases marked "held"
    are refused by the rule for an address that did not move, which must
    name the request's own card and nothing deeper. The isolating case for
    a move follows."""
    caplog.set_level(logging.DEBUG)
    rows, answers = late_second_card()
    page = open_statements(rows, answers, address={1: fragment})
    got = site.chase_collect_via_api(page)
    # Not whole. A move off the newer route can also stop the next year's
    # picker, which names "year picker" instead.
    assert got.passed_over != ()
    assert (base.CARDS[1], "2030") not in proven(got)
    read_only(page)
    no_secret_in(caplog)


def test_every_look_of_a_card_moving_to_another_cards_id_proves_nothing(open_statements):
    """Card ONE's press sets the bare route and card TWO's press moves it to
    card ONE's id, so every look of card TWO is a real move, from the bare
    route to the wrong id. A rule that took any move to one statements
    segment would prove 2030 here."""
    rows, answers = late_second_card()
    page = open_statements(rows, answers, address={0: ROUTE, 1: ROUTE + "/" + base.IDS[0]})
    got = site.chase_collect_via_api(page)
    assert got.passed_over != ()
    assert (base.CARDS[1], "2030") not in proven(got)
    read_only(page)


def test_a_reload_during_the_look_is_still_not_proof(open_statements, monkeypatch):
    """The page loading anew in the look is a page that left, wherever its
    address ends."""
    rows, answers = late_second_card()
    page = open_statements(rows, answers, address="own")
    real = site._wait_for_personal_card_rows

    def reload_then_wait(pg, account, year, **kw):
        if account == base.CARDS[1] and year == "2030":
            pg.reload()
        return real(pg, account, year, **kw)
    monkeypatch.setattr(site, "_wait_for_personal_card_rows", reload_then_wait)
    got = site.chase_collect_via_api(page)
    assert "statement rows" in got.passed_over
    assert (base.CARDS[1], "2030") not in proven(got)


def test_the_id_must_still_be_shown_to_be_the_cards(open_statements):
    """A card with no row in any year walked never shows its id, so its
    empty years stay not read, with the address following it or not."""
    rows = {(0, y): 3 for y in YEARS}
    rows.update({(1, y): 0 for y in YEARS})
    answers = docs_for_every_drawn(rows)
    for y in YEARS:
        answers[(base.IDS[1], FILTERS[y])] = answer(EMPTY)
    page = open_statements(rows, answers, address="own")
    got = site.chase_collect_via_api(page)
    assert "statement rows" in got.passed_over
    assert proven(got) == ()


def test_a_failure_file_of_a_move_elsewhere_holds_no_id_or_address(
        open_statements, make_app, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    rows, answers = late_second_card()
    page = open_statements(rows, answers, address={1: ROUTE + "/71000001"})
    with pytest.raises(SystemExit):
        make_app(page, "--discover").cmd_discover()
    [path] = failures(tmp_path)
    text = path.read_text(encoding="utf-8")
    assert json.loads(text)["reason"] == "some of the list could not be chosen"
    for secret in base.SECRETS + ("STATEMENTS/",):
        assert secret not in text, secret
    no_secret_in(caplog)


# -- the rule itself, on addresses alone ---------------------------------------------

HOME = "https://secure.chase.com/web/auth/dashboard"


@pytest.mark.parametrize("before, after, card_id, ok", [
    (HOME + "#" + ROUTE, HOME + at_card("123"), "123", True),
    (HOME + at_card("999"), HOME + at_card("123"), "123", True),
    (HOME + "#" + ROUTE.lower() + "/999", HOME + at_card("123"), "123", True),
    (HOME + at_card("999"), HOME + at_card("AbC9"), "AbC9", True),
    (HOME + at_card("999"), HOME + at_card("abc9"), "AbC9", False),
    (HOME + at_card("999"), HOME + at_card("12%33"), "1233", False),
    (HOME + at_card("999"), HOME + at_card("123"), "1234", False),
    (HOME + at_card("999"), HOME + at_card("123"), "", False),
    (HOME + at_card("999"), HOME + at_card("12/3"), "12/3", False),
    (HOME + at_card("999/x"), HOME + at_card("123"), "123", False),
    (HOME + at_card("999") + "?a=1", HOME + at_card("123"), "123", False),
    (HOME + at_card("999") + "?a=1", HOME + at_card("123") + "?a=1", "123", False),
    (HOME + at_card("999"), "https://secure.chase.com/web/other" + at_card("123"), "123", False),
    (HOME + at_card("999"), "https://example.com/web/auth/dashboard" + at_card("123"), "123", False),
    (HOME + at_card("999"), HOME + "?q=1" + at_card("123"), "123", False),
    (HOME + "#/dashboard/overview", HOME + at_card("123"), "123", False),
    (HOME + at_card("999"), HOME + "#/dashboard/documents/myDocs/123", "123", False),
    ("", HOME + at_card("123"), "123", False),
    (HOME + at_card("999"), "", "123", False),
    # An address that did not move still has to name the request's card,
    # when it names one (plan 6, decided stricter than 0.73.0).
    # Plan 34, decided. Only the start and the end are compared, so a round
    # trip through another route that ends on the card's own address is
    # taken as unchanged, as in 0.73.0. The next row pins that choice.
    (HOME + at_card("123"), HOME + at_card("123"), "123", True),
    (HOME + at_card("999"), HOME + at_card("999"), "123", False),
    # With no card in the address, nothing may move, as in 0.73.0.
    (HOME + "#" + ROUTE, HOME + "#" + ROUTE, "123", True),
    (HOME + "#" + ROUTE, HOME + "#" + ROUTE + "/", "123", True),
    (HOME + at_card("999"), HOME + "#" + ROUTE, "123", False),
    # Plan 26, the route word in small letters, the id exact.
    (HOME + at_card("999"), HOME + "#" + ROUTE.lower() + "/123", "123", True),
    # Plans 29 and 30, a slash after the id is refused (decided).
    (HOME + at_card("123"), HOME + at_card("123") + "/", "123", False),
    (HOME + at_card("999"), HOME + at_card("123") + "/", "123", False),
    # Plan 23, the decoded request id against the address as written.
    (HOME + at_card("999"), HOME + at_card("7100+0001"), "7100+0001", True),
    (HOME + at_card("999"), HOME + at_card("7100%2B0001"), "7100+0001", False),
    # Plans 24, 25, 28.
    (HOME + at_card("999"), HOME + at_card("071000001"), "71000001", False),
    (HOME + at_card("999"), HOME + at_card("71000001"), " 71000001", False),
    (HOME + at_card("999"), HOME + "#" + ROUTE + "//71000001", "71000001", False),
    (HOME + at_card("999"), HOME + "#/dashboard/overview/123", "123", False),
    (HOME + at_card("999"), HOME + "#/dashboard/mydocs/documents/statements-old/123", "123", False),
    (HOME + at_card("999"), HOME + "#/dashboard/mydocs/documents/YEAR_END_SUMMARY/123", "123", False),
    (HOME + at_card("999") + "?documentType=TAX", HOME + at_card("123"), "123", False),
    (HOME + "?documentType=TAX" + at_card("999"), HOME + "?documentType=TAX" + at_card("123"),
     "123", False),
])
def test_only_an_address_of_the_requests_own_card_counts(before, after, card_id, ok):
    assert site._address_holds(before, after, card_id) is ok
