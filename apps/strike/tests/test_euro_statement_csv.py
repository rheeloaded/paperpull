"""A European account's statement CSV is accepted, with every check a dollar
CSV gets (#305).

Only the header of a euro export has been seen, so every row here is invented
and its date is written the way a dollar row's is.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest
import strike_site as site
from paperpull_core.words import shape_tree, words_for
from test_session_and_files import download, make_app

EURO = ("Reference,Date & Time (UTC),Transaction Type,Amount EUR,Fee EUR,Amount BTC,"
        "Fee BTC,BTC Price,Destination,Description,Transaction Hash,Note")


def euro_csv(*dates, header=EURO):
    rows = [header] + ["r%d,%s,Deposit,1.00,,,,,,,," % (i, d) for i, d in enumerate(dates)]
    return ("\n".join(rows) + "\n").encode()


def test_the_pasted_euro_header_is_the_one_known():
    assert ",".join(site.CSV_COLUMNS_EUR) == EURO


def test_a_euro_csv_is_accepted_for_its_month_and_its_year():
    data = euro_csv("Oct 01 2026 09:15:00", "Oct 31 2026 23:59:59")
    assert site.csv_problem(data, 2026, 10) == ""
    assert site.csv_problem(data, 2026, None) == ""
    assert site.csv_problem(euro_csv(), 2026, 10) == ""       # a header alone


def test_a_euro_csv_is_saved_through_the_app(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, euro_csv("Oct 15 2026 12:00:00"))
    download(app)


def test_a_header_mixing_the_two_is_refused():
    mixed = EURO.replace("Fee EUR", "Fee USD")
    assert site.csv_problem(euro_csv("Oct 15 2026 12:00:00", header=mixed), 2026, 10) == (
        "its header is not that of a statement")
    other = EURO.replace("Amount EUR", "Amount GBP")
    assert site.csv_problem(euro_csv("Oct 15 2026 12:00:00", header=other), 2026, 10) == (
        "its header is not that of a statement")


def test_a_euro_row_outside_the_month_or_year_is_refused():
    data = euro_csv("Oct 15 2026 12:00:00", "Sep 15 2026 12:00:00")
    assert site.csv_problem(data, 2026, 10) == "a row is dated in another month"
    assert site.csv_problem(euro_csv("Oct 15 2025 12:00:00"), 2026, None) == (
        "a row is dated in another year")


def test_a_euro_row_of_the_wrong_width_is_refused():
    data = (EURO + "\nr1,Oct 15 2026 12:00:00,Deposit\n").encode()
    assert site.csv_problem(data, 2026, 10) == "a row has the wrong number of columns"


OCTOBER = "r1,Oct 15 2026 12:00:00,Deposit,1.00,,,,,,,,"
SEPTEMBER = "r2,Sep 15 2026 12:00:00,Deposit,1.00,,,,,,,,"


@pytest.mark.parametrize("body", [
    OCTOBER + '"a note\n' + SEPTEMBER + "\n",
    OCTOBER + '"closed"x\n' + OCTOBER + '"a note\n' + SEPTEMBER + "\n",
    OCTOBER + '"a note\n' + SEPTEMBER + '"memo"\n',
    OCTOBER + '"a note\n' + SEPTEMBER + '""\n',
    OCTOBER + '"' + "x" * 140000,
], ids=["cut short", "after a stray quote", "before a quoted note", "before an empty note", "very long"])
def test_a_csv_whose_quotes_do_not_hold_is_refused(body):
    """An open note would otherwise hold the next row, of another month."""
    data = (EURO + "\n" + body).encode()
    why = site.csv_problem(data, 2026, 10)
    assert why == "its rows cannot be read"
    assert site._CSV_CHECKS[why] == "rows"
    assert "rows" in json.dumps(shape_tree({"check": "rows"}, words_for("Strike", site)))


@pytest.mark.parametrize("note", ['"two\nlines"', '"said ""hello"", then left"', 'a 5" pipe', '""'])
@pytest.mark.parametrize("end", ["\n", "\r\n"])
def test_a_well_formed_note_is_read(note, end):
    data = (EURO + end + OCTOBER + note + end).encode()
    assert site.csv_problem(data, 2026, 10) == ""


def test_a_line_of_commas_alone_is_no_row_and_an_empty_line_is_passed_over():
    assert site.csv_problem((EURO + "\n,\n").encode(), 2026, 10) == (
        "a row has the wrong number of columns")
    for line in ('""', '" "'):
        assert site.csv_problem((EURO + "\n" + line + "\n").encode(), 2026, 10) == (
            "a row has the wrong number of columns")
    for blank in ("\n\n", "\r\n\r\n", ""):
        assert site.csv_problem((EURO + blank).encode(), 2026, 10) == ""


def test_a_euro_date_in_another_format_names_the_date_check_and_no_value():
    data = euro_csv("15.10.2026 12:00:00")
    why = site.csv_problem(data, 2026, 10)
    assert why == "the date in a row cannot be read"
    assert site.csv_facts(data, why) == {"check": "date", "columns": 12}


def test_that_failure_file_has_no_value_from_the_row(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, euro_csv("15.10.2026 12:00:00"))
    del app.write_failure
    app.cmd_discover(quiet=True)
    app.process(app._select())
    (path,) = sorted(Path(app.paths.diagnostics).glob("failure-*.json"))
    text = path.read_text(encoding="utf-8")
    report = json.loads(text)
    assert report["reason"] == "the date in a row cannot be read"
    assert report["extra"] == {"check": "date", "columns": 12}
    assert "15.10.2026" not in text
