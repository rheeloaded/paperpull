"""A header that looks like Strike's but is not one of its two says which of
Strike's own column names its cells are, by place in the app's own list and
never by their text (#305). The annual CSV of a European account came back
with 11 cells where the monthly one has 12, and its header is not known.

The files here are written by the real failure-file writer and read back.
Every value is invented.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import strike_site as site
from test_a_rejected_csv_writes_its_shape import run_rejected, the_file

ANNUAL = [c for c in site.CSV_COLUMNS_EUR if c != "Note"]      # 11 cells
NAME = "Zorvexquill"


def written(tmp_path, monkeypatch, cells):
    data = (",".join(cells) + "\n").encode()
    return json.loads(the_file(run_rejected(tmp_path, monkeypatch, data)))


def place(name):
    return site._KNOWN_NAMES.index(name) + 1


def test_an_eleven_column_header_missing_note_says_which_names_it_holds(tmp_path, monkeypatch):
    report = written(tmp_path, monkeypatch, ANNUAL)
    assert report["reason"] == "its header is not that of a statement"
    assert report["extra"] == {"check": "header", "columns": 11,
                               "names_at": [place(c) for c in ANNUAL]}


def test_a_cell_that_is_not_strikes_is_told_by_position_only(tmp_path, monkeypatch):
    cells = list(ANNUAL)
    cells[4] = NAME
    report = written(tmp_path, monkeypatch, cells)
    assert report["extra"]["names_at"][4] == 0
    assert [i for i, p in enumerate(report["extra"]["names_at"]) if not p] == [4]
    assert NAME.lower() not in the_file_text(tmp_path)


def the_file_text(tmp_path):
    (path,) = sorted(tmp_path.rglob("failure-*.json"))
    return path.read_text(encoding="utf-8").lower()


def test_a_headerless_row_that_holds_both_anchor_words_tells_no_cell(tmp_path, monkeypatch):
    # The review's case: a transaction whose Description and Note hold the
    # words a header has. Its reference is a transaction's, not "Reference".
    row = ["tx-" + NAME, "Oct 15 2026 12:00:00", "Deposit", "1.5", "0.1", "0.00002", "0",
           "60000", "bc1" + NAME, "Reference", NAME + "hash", "Date & Time (UTC)"]
    report = written(tmp_path, monkeypatch, row)
    assert report["extra"] == {"check": "header", "columns": 12}
    text = the_file_text(tmp_path)
    for secret in (NAME, "deposit", "oct 15", "60000", "bc1", "reference"):
        assert secret not in text, secret


def test_a_first_cell_of_reference_with_foreign_cells_tells_nothing(tmp_path, monkeypatch):
    report = written(tmp_path, monkeypatch, ["Reference", NAME, "Datum", "Art"])
    assert report["extra"] == {"check": "header", "columns": 4}
    assert NAME.lower() not in the_file_text(tmp_path)


def test_a_first_record_without_the_names_tells_none(tmp_path, monkeypatch):
    report = written(tmp_path, monkeypatch, ["Deposit", "Note", "Amount EUR"])
    assert report["extra"] == {"check": "header", "columns": 3}


def test_a_header_of_too_many_cells_tells_none(tmp_path, monkeypatch):
    report = written(tmp_path, monkeypatch, ["Reference"] + ["Note"] * 24)
    assert report["extra"] == {"check": "header", "columns": 25}


def test_both_known_headers_still_pass_and_a_foreign_one_still_fails():
    for header in site.CSV_HEADERS:
        assert site.csv_problem((",".join(header) + "\n").encode(), 2025, None) == ""
    data = b"Referenz,Datum,Art\n"
    why = site.csv_problem(data, 2025, None)
    assert why and site.csv_facts(data, why) == {"check": "header", "columns": 3}


def test_a_header_followed_by_a_row_in_a_file_with_only_carriage_returns_still_says_its_names(
        tmp_path, monkeypatch):
    row = ["r1", "Oct 15 2026 12:00:00"] + ["x"] * 9
    data = ("\r".join([",".join(ANNUAL), ",".join(row)]) + "\r").encode()
    report = json.loads(the_file(run_rejected(tmp_path, monkeypatch, data)))
    assert report["extra"] == {"check": "header", "columns": 11,
                               "names_at": [place(c) for c in ANNUAL]}


def test_a_short_first_line_that_starts_with_reference_tells_no_names(tmp_path, monkeypatch):
    for n, cells in enumerate((["Reference", "Note"], ["Reference", "Note", "Amount EUR"])):
        (tmp_path / str(n)).mkdir()
        report = written(tmp_path / str(n), monkeypatch, cells)
        assert report["extra"] == {"check": "header", "columns": len(cells)}
