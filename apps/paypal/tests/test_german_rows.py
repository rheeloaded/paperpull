"""A German business account writes a statement's days day first, with a two
digit year, 01.10.26 - 31.10.26, and runs a row's made date and time
together, 08.12.202622:41:32 (#284). No browser. The shapes are the four
rows a tester saw, with every other value invented.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import paypal_site as site

CREATED = "08.12.202622:41:32"
ROWS = [  # what each drawn row's words say, as the table runs its cells together
    CREATED + " 01.07.26 - 30.09.26 Auf Anfrage PDF Bereit Herunterladen",
    "08.12.202622:41:25 01.10.26 - 08.12.26 Bis 20:29 Auf Anfrage PDF Bereit Herunterladen",
    "08.12.202622:36:34 01.10.26 - 31.10.26 Auf Anfrage PDF Bereit Herunterladen",
    "08.12.202622:36:15 01.11.26 - 30.11.26 Auf Anfrage PDF Bereit Herunterladen",
]
DURATIONS = ["01.07.26 - 30.09.26", "01.10.26 - 08.12.26 Bis 20:29", "01.10.26 - 31.10.26",
             "01.11.26 - 30.11.26"]
PERIODS = [site.period_of({"duration": d}) for d in DURATIONS]


@pytest.mark.parametrize("written, days", [
    ("01.10.26 - 31.10.26", ["2026-10-01", "2026-10-31"]),
    ("1.9.26 - 30.9.26", ["2026-09-01", "2026-09-30"]),
    ("01.10.26 - 08.12.26 Bis 20:29", ["2026-10-01", "2026-12-08"]),
    ("01.10.26 - 08.12.26\nBis 20:29", ["2026-10-01", "2026-12-08"]),
    ("31.10.26.", ["2026-10-31"]),
])
def test_a_day_first_date_with_a_two_digit_year_is_read(written, days):
    assert site.days_in(written) == days


@pytest.mark.parametrize("written", [
    CREATED, "08.12.2026 22:41:32", "08.12.2026", "01.10.262", "1.1.2", "1.1.26.1", "1.1.26.5.6",
    "31.02.26", "32.01.26", "01.13.26", "1.10.2026.",
])
def test_a_four_digit_year_or_a_date_run_on_is_never_cut_into_one(written):
    assert site.days_in(written) == [], written


def test_a_full_stop_after_a_date_is_the_end_of_a_sentence():
    assert site.days_in("1.10.26.") == ["2026-10-01"]


def test_the_created_cell_run_together_with_its_time_names_no_day():
    assert site.days_in(CREATED) == []
    assert site.days_in(ROWS[1]) == ["2026-10-01", "2026-12-08"]


def test_a_day_is_read_day_first_never_month_first():
    assert site.days_in("03.04.26") == ["2026-04-03"]
    assert site.days_in("3/4/26") == ["2026-03-04"]          # the US form is unchanged
    assert site.days_in("13.01.26") == ["2026-01-13"]
    assert site.days_in("01.13.26") == []                     # there is no 13th month


@pytest.mark.parametrize("written, period", list(zip(DURATIONS, PERIODS)))
def test_each_of_the_four_durations_is_read(written, period):
    got = site.period_of({"duration": written, "createdOn": "2026-12-08T21:41:32Z"})
    assert got == period and got.dayfirst


def test_the_running_period_is_read_as_the_us_one_is():
    """Bis 20:29 is a time of day after the days, as Until 5:59 PM is, and is
    left out the same way. The period is the days that precede it."""
    german = site.period_of({"duration": "01.10.26 - 08.12.26 Bis 20:29"})
    us = site.period_of({"duration": "10/01/26 - 12/08/26 Until 8:29 PM"})
    assert german == us == site.Period("2026-10-01", "2026-12-08")
    assert german.dayfirst and not us.dayfirst
    row = {"fileFormat": "PDF", "reportStatus": "COMPLETED",
           "duration": "01.10.26 - 08.12.26 Bis 20:29"}
    assert site.read_row(row) == (site.READY, german)
    assert german.month() is None       # not a whole month, so a custom statement


def test_the_four_periods_have_their_own_identities_and_names():
    assert len({p.href() for p in PERIODS}) == 4
    assert len({p.title() for p in PERIODS}) == 4
    assert len({p.identity() for p in PERIODS}) == 4
    assert PERIODS[2].title() == "Monthly Statement - October 2026"
    assert PERIODS[1].title() == "Statement - 2026-10-01 to 2026-12-08"
    assert PERIODS[2].covers() != PERIODS[1].covers()


@pytest.mark.parametrize("n", range(4))
def test_each_drawn_row_is_found_by_its_days_and_no_other(n):
    index, level, why = site.choose_row(ROWS, PERIODS[n])
    assert (index, level, why) == (n, 2, "")


def test_the_overlapping_october_rows_are_told_apart():
    october, running = PERIODS[2], PERIODS[1]
    assert site.choose_row(ROWS, october)[0] == 2
    assert site.choose_row(ROWS, running)[0] == 1
    # Neither row names the other's last day.
    assert october.named_in(ROWS[1]) == 0 and running.named_in(ROWS[2]) == 0


def test_the_created_cell_does_not_stand_for_a_two_digit_year_of_2020():
    """08.12.20 begins the created cell, and a statement ending 08.12.20
    would be named by it if a two digit year were cut out of 2026's."""
    old = site.Period("2020-10-01", "2020-12-08", dayfirst=True)
    assert old.named_in(ROWS[1]) == 0
    assert site.choose_row(ROWS, old)[2] == site.NO_ROW


def test_the_german_download_control_is_the_one_pressed():
    assert site.is_safe_control("Herunterladen")
    assert site.is_download_control(["Herunterladen"], {"shows": "Herunterladen", "named": []})
    assert site.DOWNLOAD_LABEL_RE.match("herunterladen")
    # Other German words are not a way to download.
    for label in ("Erstellen", "Herunterladen und löschen", "Löschen", "Bereit", "PDF"):
        assert not site.is_download_control([label], {"shows": label, "named": []}), label


def test_the_day_first_flag_is_kept_in_the_address_and_never_in_which_statement_it_is():
    german = PERIODS[2]
    assert german.href().endswith("&order=dmy")
    back = site.business_ref(german.href())
    assert back == german and back.dayfirst
    assert not site.business_ref(site.Period("2026-10-01", "2026-10-31").href()).dayfirst
    assert site.Period("2026-10-01", "2026-10-31", dayfirst=True) == site.Period(
        "2026-10-01", "2026-10-31")


# -- a report known only by its made day (#284) ------------------------------

MADE = site.Period(created="2026-12-08")


def test_a_report_known_by_its_made_day_is_its_own_row_and_not_a_neighbors_range():
    """Its made day is told by the timestamp 08.12.202622:41:32 and by no
    range's last day, 08.12.26, so the running report's row is not its row."""
    running = ROWS[1].replace("08.12.202622", "07.12.202622")
    rows = [running, "08.12.202622:41:32 Auf Anfrage PDF Bereit Herunterladen"]
    assert MADE.named_in(rows[0]) == 0
    assert MADE.named_in(rows[1]) == 2
    assert site.choose_row(rows, MADE) == (1, 2, "")
    # With the running report alone, nothing is pressed.
    assert site.choose_row([running], MADE)[0] == -1
    # A day with no time after it is no made day.
    assert MADE.named_in("08.12.2026 - 09.12.2026 PDF Bereit") == 0
    assert MADE.named_in("8.12.202622:41 PDF") == 2


def test_two_rows_made_the_same_day_press_nothing():
    rows = ["08.12.202622:41:32 PDF Bereit", "08.12.202610:00:00 PDF Bereit"]
    assert site.choose_row(rows, MADE)[2] == site.MANY_ROWS


def test_the_american_path_has_no_such_confusion():
    """A range's last day, 12/08/26, is not a made day of 12/08/2026."""
    made = site.Period(created="2026-12-08")
    ranged = "10/01/26 - 12/08/26 Until 8:29 PM PDF Ready Download"
    assert made.named_in(ranged) == 0
    assert made.named_in("Dec 8, 2026 PDF Ready Download") == 2
    assert made.named_in("12/08/2026 PDF Ready") == 2
    # And the American period is matched as it was.
    us = site.period_of({"duration": "10/01/26 - 12/08/26"})
    assert not us.dayfirst and us.named_in(ranged) == 2


@pytest.mark.parametrize("row", [
    "1.9.26 - 30.9.26 PDF Bereit", "01.9.26 - 30.9.26", "1.09.26 - 30.09.26",
    "01.09.26 - 30.09.26", "1.9.2026 - 30.9.2026",
])
def test_every_spelling_the_list_is_read_by_is_matched_in_a_row(row):
    period = site.period_of({"duration": "1.9.26 - 30.9.26"})
    assert period == site.Period("2026-09-01", "2026-09-30") and period.dayfirst
    assert period.named_in(row) == 2


def test_a_day_is_not_found_inside_a_longer_one():
    period = site.period_of({"duration": "1.9.26 - 30.9.26"})
    assert period.named_in("11.9.26 - 30.9.26") == 0      # another range
    assert period.named_in("1.9.26 - 130.9.26") == 0
    assert period.named_in("21.9.26 - 30.9.261") == 0


# -- the place a day is written decides what it is (#284) -----------------------

MADE_ROWS = [
    # (what a made day is written as, the made day's row, a range ending on it,
    #  a range starting on it, a range of the same days in the other order)
    ("US short", "12/08/26 10:00 AM", "10/01/2026 - 12/08/2026 Until 5:59 PM",
     "12/08/26 - 12/31/26", "12/09/2026"),
    ("US long", "12/08/2026", "10/01/26 - 12/08/26", "12/08/2026 - 12/31/2026", "12/09/2026"),
    ("named month", "Dec 8, 2026", "Oct 1, 2026 - Dec 8, 2026", "Dec 8, 2026 - Dec 31, 2026",
     "Dec 9, 2026"),
    ("German", "08.12.202622:41:32", "01.10.26 - 08.12.26 Bis 20:29", "08.12.26 - 31.12.26",
     "09.12.202610:00:00"),
]


@pytest.mark.parametrize("kind, made_cell, ends, starts, other", MADE_ROWS,
                         ids=[r[0] for r in MADE_ROWS])
def test_a_made_day_is_never_taken_from_a_range_and_a_range_never_from_a_made_day(
        kind, made_cell, ends, starts, other):
    made = site.Period(created="2026-12-08")
    target = made_cell + " PDF Ready Download"
    neighbor_ends = other + " " + ends + " PDF Ready Download"
    neighbor_starts = other + " " + starts + " PDF Ready Download"
    assert made.named_in(target) == 2, kind
    assert made.named_in(neighbor_ends) == 0 and made.named_in(neighbor_starts) == 0, kind
    # Alone with a neighbor, only the target is chosen, and a neighbor alone presses nothing.
    for rows in ([target, neighbor_ends], [neighbor_starts, target, neighbor_ends]):
        index = rows.index(target)
        assert site.choose_row(rows, made) == (index, 2, ""), (kind, rows)
    assert site.choose_row([neighbor_ends], made)[0] == -1
    assert site.choose_row([neighbor_ends, neighbor_starts], made)[0] == -1
    # A range is found by a range, and the made day's cell is not one.
    got = site.period_of({"duration": ends.split(" Until")[0].split(" Bis")[0]})
    assert got.named_in(neighbor_ends) == 2 and got.named_in(target) < 2, kind
    assert site.choose_row([target, neighbor_ends], got)[:2] == (1, 2), kind


def test_two_rows_that_both_hold_the_made_day_press_nothing():
    made = site.Period(created="2026-12-08")
    rows = ["12/08/26 10:00 AM PDF", "Dec 8, 2026 PDF"]
    assert site.choose_row(rows, made)[2] == site.MANY_ROWS


def test_the_ranges_of_a_row_are_taken_out_whatever_their_spelling():
    for text, ranges in [
        ("a 10/01/26 - 12/08/26 Until 5:59 PM b", [("2026-10-01", "2026-12-08")]),
        ("a 01.10.26 - 08.12.26 Bis 20:29 b", [("2026-10-01", "2026-12-08")]),
        ("a Oct 1, 2026 to Dec 8, 2026 b", [("2026-10-01", "2026-12-08")]),
        ("a 2026-10-01 - 2026-12-08 b", [("2026-10-01", "2026-12-08")]),
        ("12/08/26 10:00 AM 10/01/2026 - 12/08/2026", [("2026-10-01", "2026-12-08")]),
    ]:
        got, rest = site.split_ranges(text)
        assert got == ranges, text
        assert "12/08/2026" not in rest and "08.12.26" not in rest and "Until" not in rest, rest


@pytest.mark.parametrize("duration", [
    {"startDate": "01.10.26", "endDate": "31.10.26"}, ["01.10.26", "31.10.26"],
    {"from": "01.10.26", "to": "31.10.26"}, "01.10.26 - 31.10.26",
    {"value": "01.10.26 - 31.10.26"},
])
def test_the_day_order_is_read_from_the_same_values_whatever_the_shape(duration):
    period = site.period_of({"duration": duration})
    assert period == site.Period("2026-10-01", "2026-10-31") and period.dayfirst
    assert period.named_in("01.10.26 - 31.10.26") == 2
    assert period.identity().strong()["start"] == site.day_first_variants("2026-10-01")


@pytest.mark.parametrize("duration", [
    {"startDate": "10/01/26", "endDate": "10/31/26"}, ["2026-10-01", "2026-10-31"],
    "10/01/26 - 10/31/26", {"from": "Oct 1, 2026", "to": "Oct 31, 2026"},
])
def test_an_american_or_iso_structured_duration_is_not_day_first(duration):
    period = site.period_of({"duration": duration})
    assert period == site.Period("2026-10-01", "2026-10-31") and not period.dayfirst


def test_a_range_that_shares_only_the_last_day_is_never_the_period():
    nov = site.period_of({"duration": "01.11.26 - 08.12.26"})
    running = "07.12.202622:41:25 01.10.26 - 08.12.26 Bis 20:29 PDF Bereit Herunterladen"
    assert nov.named_in(running) == 0
    assert site.choose_row([running], nov)[0] == -1
    assert nov.named_in("01.11.26 - 08.12.26 PDF") == 2
    # A row with no range at all still names a last day alone.
    assert nov.named_in("Requested 08.12.26 PDF") == 1


def test_a_dotted_made_day_is_read_day_first_only():
    august_12 = site.Period(created="2026-08-12")
    december_8 = site.Period(created="2026-12-08")
    for row in ("08.12.2026 22:41:32 PDF", "08.12.202622:41:32 PDF"):
        assert december_8.named_in(row) == 2
        assert august_12.named_in(row) == 0, row
    assert august_12.named_in("12.08.2026 22:41 PDF") == 2
    assert site.choose_row(["08.12.2026 22:41:32 PDF", "12.08.2026 10:00:00 PDF"],
                           december_8) == (0, 2, "")


def test_a_range_in_iso_timestamps_is_a_range_and_its_days_are_no_made_day():
    text = "2031-08-01T07:00:00Z/2031-08-31T23:59:59Z Sep 2, 2031 PDF"
    ranges, rest = site.split_ranges(text)
    assert ranges == [("2031-08-01", "2031-08-31")] and "2031-08-31" not in rest
    assert site.Period(created="2031-08-31").named_in(text) == 0
    assert site.Period(created="2031-09-02").named_in(text) == 2
