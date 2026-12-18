"""A header that looks like Strike's but is not one of its two says which of
Strike's own column names it holds and where, and where its other cells are
(#305). The annual CSV of a European account came back with 11 cells where
the monthly one has 12, and the header of the annual one is not known.

Every value is invented. Only words of the app's own list are ever told.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import strike_site as site

ANNUAL = [c for c in site.CSV_COLUMNS_EUR if c != "Note"]      # 11 cells
NAME = "Zorvexquill"


def facts(cells, year=2025, month=None):
    data = (",".join(cells) + "\n").encode()
    why = site.csv_problem(data, year, month)
    return why, site.csv_facts(data, why)


def test_an_eleven_column_header_missing_note_is_refused_and_told():
    why, got = facts(ANNUAL)
    assert why == "its header is not that of a statement"
    assert got["check"] == "header" and got["columns"] == 11
    assert [n for n, _ in got["known"]] == ANNUAL
    assert got["unknown_at"] == []


def test_a_cell_that_is_not_strikes_is_told_by_position_only():
    cells = list(ANNUAL)
    cells[4] = NAME
    why, got = facts(cells)
    assert got["unknown_at"] == [4]
    assert NAME not in str(got)
    assert ["Fee EUR", 4] not in got["known"]


def test_a_first_record_without_the_two_anchor_names_tells_no_names():
    why, got = facts(["Deposit", "Note", "Amount EUR"])
    assert got == {"check": "header", "columns": 3}


def test_both_known_headers_still_pass_and_a_foreign_one_still_fails():
    for header in site.CSV_HEADERS:
        assert site.csv_problem((",".join(header) + "\n").encode(), 2025, None) == ""
    why, got = facts(["Referenz", "Datum", "Art"])
    assert why and got == {"check": "header", "columns": 3}
