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
PERIODS = [site.Period("2026-07-01", "2026-09-30"), site.Period("2026-10-01", "2026-12-08"),
           site.Period("2026-10-01", "2026-10-31"), site.Period("2026-11-01", "2026-11-30")]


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
    assert site.period_of({"duration": written, "createdOn": "2026-12-08T21:41:32Z"}) == period


def test_the_running_period_is_read_as_the_us_one_is():
    """Bis 20:29 is a time of day after the days, as Until 5:59 PM is, and is
    left out the same way. The period is the days that precede it."""
    german = site.period_of({"duration": "01.10.26 - 08.12.26 Bis 20:29"})
    us = site.period_of({"duration": "10/01/26 - 12/08/26 Until 8:29 PM"})
    assert german == us == site.Period("2026-10-01", "2026-12-08")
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
    old = site.Period("2020-10-01", "2020-12-08")
    assert old.named_in(ROWS[1]) == 0
    assert site.choose_row(ROWS, old)[2] == site.NO_ROW


def test_the_german_download_control_is_the_one_pressed():
    assert site.is_safe_control("Herunterladen")
    assert site.is_download_control(["Herunterladen"], {"shows": "Herunterladen", "named": []})
    assert site.DOWNLOAD_LABEL_RE.match("herunterladen")
    # Other German words are not a way to download.
    for label in ("Erstellen", "Herunterladen und löschen", "Löschen", "Bereit", "PDF"):
        assert not site.is_download_control([label], {"shows": label, "named": []}), label
