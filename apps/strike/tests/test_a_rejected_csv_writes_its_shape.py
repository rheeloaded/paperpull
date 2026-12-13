"""A statement CSV Strike sent that this app rejects says which check it
failed and how wide its first record is, and nothing else of it.

A tester's European account had every month's CSV rejected, and the failure
file said only "unnamed step" (#305). It now says which check failed and how
many cells the first record has. Which of those cells match a column of
Strike's is not told, since a headerless export's first record is a
transaction and a cell of it may read like a column's name (review of
#305). The header's own words are asked of the tester instead.

Every value is invented.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import strike_site as site
from test_session_and_files import download, make_app, month_csv

NAME = "Zorvexquill"
FOREIGN = ["Referenz", "Datum (UTC)", "Art", "Betrag EUR", "Gebuehr EUR", NAME + " Konto",
           "Note"]
EU_ROW = ["r1", "Oct 15 2026 12:00:00", "Einzahlung", "123.45", "0.10", "AB12CD34", "x"]


def eu_csv():
    return ("\n".join([",".join(FOREIGN), ",".join(EU_ROW)]) + "\n").encode()


def the_file(app):
    (path,) = sorted(Path(app.paths.diagnostics).glob("failure-*.json"))
    return path.read_text(encoding="utf-8")


def run_rejected(tmp_path, monkeypatch, data):
    app = make_app(tmp_path, monkeypatch, data)
    del app.write_failure          # the real one, not the stub
    app.cmd_discover(quiet=True)
    app.process(app._select())
    return app


def test_a_rejected_european_csv_says_its_check_and_its_width(tmp_path, monkeypatch):
    app = run_rejected(tmp_path, monkeypatch, eu_csv())
    report = json.loads(the_file(app))
    assert report["step"] == "save the statement csv"
    assert report["reason"] == "its header is not that of a statement"
    assert report["extra"] == {"check": "header", "columns": len(FOREIGN)}


def test_no_header_cell_row_or_amount_comes_out(tmp_path, monkeypatch):
    app = run_rejected(tmp_path, monkeypatch, eu_csv())
    text = the_file(app).lower()
    for secret in (NAME, "Gebuehr", "Einzahlung", "Referenz", "Betrag", "Konto",
                   "123.45", "AB12CD34", "Oct 15 2026"):
        assert secret.lower() not in text, secret


def test_the_run_still_records_the_month_failed_and_keeps_the_pdf(tmp_path, monkeypatch):
    app = run_rejected(tmp_path, monkeypatch, eu_csv())
    (rec,) = app.progress.data.values()
    assert rec["state"] == "Failed" or "failed" in str(rec["state"]).lower()
    assert rec["pdf_path"] and Path(rec["pdf_path"]).exists()
    assert not rec.get("csv_ok")


def test_a_good_csv_writes_no_failure_file(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, month_csv("Oct 15 2026 12:00:00"))
    del app.write_failure
    download(app)
    assert not list(Path(app.paths.diagnostics).glob("failure-*.json"))


def test_a_good_header_with_a_short_row_names_the_width_check():
    header = ",".join(site.CSV_COLUMNS)
    data = (header + "\nr1,Oct 15 2026 12:00:00,Deposit\n").encode()
    why = site.csv_problem(data, 2026, 10)
    assert site.csv_facts(data, why) == {"check": "width", "columns": 12}


def test_facts_of_bytes_that_are_not_text_are_only_the_check():
    assert site.csv_facts(b"\xff\xfe", "it is not text") == {"check": "text"}
    assert site.csv_facts(b"", "nothing came back") == {"check": "empty"}


FIRST_RECORDS = [b"Deposit,Alice Smith,October\n",
                 b"Deposit,Note,\n",
                 b"24 June 2026,Monday,Note\n",
                 b"Date,Amount (EUR),Fee (EUR),Address Line 2\n",
                 b"2026-10-03 12:00:00,Note,1.5\n"]


def test_no_cell_of_any_first_record_is_told_in_any_form(tmp_path, monkeypatch):
    for n, data in enumerate(FIRST_RECORDS):
        (tmp_path / str(n)).mkdir()
        app = run_rejected(tmp_path / str(n), monkeypatch, data)
        report = json.loads(the_file(app))
        cells = data.decode().strip().split(",")
        assert report["extra"] == {"check": report["extra"]["check"], "columns": len(cells)}
        text = json.dumps(report).lower()
        for word in ("deposit", "alice", "smith", "october", "june", "monday",
                     "amount", "address", "line", "eur", "aaa"):
            assert word not in text, (n, word)
        # Every file carries a "note" of its own, so the cell is looked for
        # in what is told of the CSV.
        assert "note" not in json.dumps(report["extra"]).lower(), n


def test_the_annual_rejection_writes_the_same_facts(tmp_path, monkeypatch):
    app = make_app(tmp_path, monkeypatch, eu_csv())
    del app.write_failure
    monkeypatch.setattr(site, "list_statements",
                        lambda page: [{"type": "Year", "year": 2025, "month": None}])
    app.cmd_discover(quiet=True)
    app.process(app._select())
    report = json.loads(the_file(app))
    assert report["step"] == "save the annual transactions csv"
    assert report["extra"] == {"check": "header", "columns": len(FOREIGN)}
    assert NAME.lower() not in json.dumps(report).lower()


def test_each_check_a_row_can_fail_is_named():
    header = ",".join(site.CSV_COLUMNS)
    row = ["r1", "", "Deposit"] + ["x"] * 9
    for when, check in (("not a date", "date"), ("Oct 15 2025 12:00:00", "span")):
        row[1] = when
        data = (header + "\n" + ",".join(row) + "\n").encode()
        why = site.csv_problem(data, 2026, 10)
        assert site.csv_facts(data, why) == {"check": check, "columns": 12}, when


def test_no_csv_coming_back_writes_the_empty_check_through_the_app(tmp_path, monkeypatch):
    app = run_rejected(tmp_path, monkeypatch, b"")
    report = json.loads(the_file(app))
    assert report["step"] == "save the statement csv"
    assert report["reason"] == "nothing came back"
    assert report["extra"] == {"check": "empty"}
