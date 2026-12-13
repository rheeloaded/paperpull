"""A statement CSV Strike sent that this app rejects says how it differed.

A tester's European account had every month's CSV rejected, and the failure
file said only that the header was wrong (#305), so there was nothing to
build the European export's format from. The file now holds how many
columns the header has, how many of Strike's own are in it, which are
missing, and how many are not Strike's, each of those as its shape only.
No row, date, amount or header cell comes out as it was.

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


def test_a_rejected_european_csv_writes_the_shape_of_its_header(tmp_path, monkeypatch):
    app = run_rejected(tmp_path, monkeypatch, eu_csv())
    report = json.loads(the_file(app))
    assert report["step"] == "save the statement csv"
    assert report["reason"] == "its header is not that of a statement"
    facts = report["extra"]
    assert facts["check"] == "header"
    assert facts["columns"] == len(FOREIGN)
    assert facts["present"] == len([c for c in site.CSV_COLUMNS if c in FOREIGN])
    assert facts["present"] == 1          # Note is Strike's, Referenz is not
    assert facts["missing"] == [i for i, c in enumerate(site.CSV_COLUMNS, 1)
                                if c not in FOREIGN]
    assert facts["unknown"] == len(FOREIGN) - facts["present"]
    assert facts["known_order"] == [site.CSV_COLUMNS.index("Note") + 1]
    assert set(facts) == {"check", "columns", "present", "missing", "unknown", "known_order", "duplicate"}


def test_no_raw_header_cell_row_or_amount_comes_out(tmp_path, monkeypatch):
    app = run_rejected(tmp_path, monkeypatch, eu_csv())
    text = the_file(app)
    for secret in (NAME, "Gebuehr", "Einzahlung",
                   "123.45", "AB12CD34", "Oct 15 2026"):
        assert secret.lower() not in text.lower(), secret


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


def test_the_facts_of_a_good_header_with_a_bad_row_hold_no_unknown_column():
    header = ",".join(site.CSV_COLUMNS)
    data = (header + "\nr1,Oct 15 2026 12:00:00,Deposit\n").encode()
    why = site.csv_problem(data, 2026, 10)
    facts = site.csv_facts(data, why)
    assert facts == {"check": "width", "columns": 12, "present": 12, "missing": [],
                     "unknown": 0, "known_order": list(range(1, 13)), "duplicate": 0}


def test_facts_of_bytes_that_are_not_text_are_only_the_check():
    assert site.csv_facts(b"\xff\xfe", "it is not text") == {"check": "text"}
    assert site.csv_facts(b"", "nothing came back") == {"check": "empty"}


SOL = [b"Deposit,Alice Smith,October\n",
       b"24 June 2026,Monday,Note\n",
       b"Date,Amount (EUR),Fee (EUR),Address Line 2\n"]


def test_no_text_of_any_first_record_comes_out_in_any_form(tmp_path, monkeypatch):
    for n, data in enumerate(SOL):
        (tmp_path / str(n)).mkdir()
        app = run_rejected(tmp_path / str(n), monkeypatch, data)
        report = json.loads(the_file(app))
        facts = report["extra"]
        assert set(facts) in ({"check", "columns", "present", "missing", "unknown",
                               "known_order", "duplicate"}, {"check", "columns", "data"})
        assert all(isinstance(v, (int, list)) or v == "header" for v in facts.values())
        assert all(isinstance(i, int) for i in facts.get("known_order", []) + facts.get("missing", []))
        text = json.dumps(report).lower()
        for word in ("deposit", "alice", "smith", "october", "june", "monday",
                     "amount", "address", "line", "eur", "aaa", "other", "short"):
            assert word not in text, (n, word)


def test_a_swapped_canonical_header_shows_the_swap():
    cols = list(site.CSV_COLUMNS)
    cols[0], cols[1] = cols[1], cols[0]
    facts = site.csv_facts((",".join(cols) + "\n").encode(), "its header is not that of a statement")
    assert facts["known_order"] == [2, 1] + list(range(3, 13))
    assert facts["present"] == 12 and facts["missing"] == [] and facts["unknown"] == 0


def test_the_annual_rejection_writes_the_same_facts(tmp_path, monkeypatch):
    from paperpull_core.testkit import sample_pdf
    app = make_app(tmp_path, monkeypatch, eu_csv())
    del app.write_failure
    monkeypatch.setattr(site, "list_statements",
                        lambda page: [{"type": "Year", "year": 2025, "month": None}])
    app.cmd_discover(quiet=True)
    app.process(app._select())
    report = json.loads(the_file(app))
    assert report["step"] == "save the annual transactions csv"
    assert report["extra"]["check"] == "header"
    assert report["extra"]["unknown"] == len(FOREIGN) - 1
    assert NAME.lower() not in json.dumps(report).lower()


def test_a_swap_after_twenty_unknown_columns_still_shows():
    cols = list(site.CSV_COLUMNS)
    cols[0], cols[1] = cols[1], cols[0]
    header = ",".join(["col" + chr(97 + i) for i in range(20)] + cols)
    facts = site.csv_facts((header + "\n").encode(), "its header is not that of a statement")
    assert facts["known_order"] == [2, 1] + list(range(3, 13))
    assert facts["unknown"] == 20 and facts["columns"] == 32


def test_a_repeated_column_cannot_hide_the_order_of_the_rest():
    first = site.CSV_COLUMNS[0]
    header = ",".join([first] * 12 + list(site.CSV_COLUMNS[1:][::-1]))
    facts = site.csv_facts((header + "\n").encode(), "its header is not that of a statement")
    assert facts["duplicate"] == 11
    assert facts["known_order"] == [1] + list(range(12, 1, -1))


def test_a_row_where_a_header_should_be_says_only_how_wide_it_is():
    """A headerless export's first row is a transaction, and one of its
    cells may read like a column of Strike's, Note say. Which column it
    matched would tell what the row holds, so only its width is told."""
    row = b"2026-10-03 12:00:00,Note,1.5\n"
    facts = site.csv_facts(row, "its header is not that of a statement")
    assert facts == {"check": facts["check"], "columns": 3, "data": True}
