"""The annual transactions CSV of a European account is accepted for the
annual entry (#305). Its header has its own names, Transaction ID and Time
(UTC), and a Status column. Every value here is invented.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import strike_site as site

ANNUAL = ("Transaction ID,Time (UTC),Status,Transaction Type,Amount EUR,Fee EUR,"
          "Amount BTC,Fee BTC,Description,Exchange Rate,Transaction Hash")


def annual_csv(*dates, header=ANNUAL):
    rows = [header] + ["t%d,%s,Completed,Deposit,1.00,,,,,," % (i, d)
                       for i, d in enumerate(dates)]
    return ("\n".join(rows) + "\n").encode()


def test_the_pasted_header_is_the_one_known():
    assert ",".join(site.CSV_COLUMNS_ANNUAL_EUR) == ANNUAL


def test_it_is_accepted_for_the_year_and_for_a_saved_file():
    data = annual_csv("Jan 01 2026 00:00:00", "Dec 31 2026 23:59:59")
    assert site.csv_problem(data, 2026, None) == ""
    assert site.csv_problem(data) == ""
    assert site.csv_problem(annual_csv(), 2026, None) == ""        # a header alone


def test_it_is_not_accepted_for_a_month():
    data = annual_csv("Oct 15 2026 12:00:00")
    assert site.csv_problem(data, 2026, 10) == "its header is not that of a statement"


def test_a_dollar_twin_is_not_accepted():
    twin = ANNUAL.replace("Amount EUR", "Amount USD").replace("Fee EUR", "Fee USD")
    data = annual_csv("Oct 15 2026 12:00:00", header=twin)
    assert site.csv_problem(data, 2026, None) == "its header is not that of a statement"


def test_the_year_is_checked_by_the_time_column():
    assert site.csv_problem(annual_csv("Oct 15 2025 12:00:00"), 2026, None) == (
        "a row is dated in another year")
    assert site.csv_problem(annual_csv("Oct 15 2026 12:00:00", "Mar 03 2024 01:00:00"),
                            2026, None) == "a row is dated in another year"


def test_a_date_in_an_unfamiliar_form_is_refused_and_named():
    for odd in ("2026-10-15 12:00:00", "15.10.2026 12:00:00", "10/15/2026", ""):
        data = annual_csv(odd)
        why = site.csv_problem(data, 2026, None)
        assert why == "the date in a row cannot be read", odd
        assert site.csv_facts(data, why)["check"] == "date"


def test_a_row_of_the_wrong_width_is_refused():
    data = (ANNUAL + "\nt1,Oct 15 2026 12:00:00,Completed\n").encode()
    assert site.csv_problem(data, 2026, None) == "a row has the wrong number of columns"


def test_a_quote_left_open_is_refused():
    data = (ANNUAL + '\nt1,Oct 15 2026 12:00:00,Completed,Deposit,1,,,,"a note\n'
            "t2,Oct 16 2025 12:00:00,Completed,Deposit,1,,,,,,\n").encode()
    assert site.csv_problem(data, 2026, None) == "its rows cannot be read"


def test_a_header_near_the_annual_one_says_which_names_it_holds():
    cells = ANNUAL.split(",")
    cells[8] = "Zorvexquill"
    data = (",".join(cells) + "\n").encode()
    why = site.csv_problem(data, 2026, None)
    facts = site.csv_facts(data, why)
    assert facts["check"] == "header" and facts["columns"] == 11
    assert facts["names_at"][8] == 0
    assert all(p for i, p in enumerate(facts["names_at"]) if i != 8)
    assert "Zorvexquill" not in str(facts)


def test_a_first_cell_of_transaction_id_with_foreign_cells_tells_nothing():
    data = b"Transaction ID,Zorvexquill,Datum,Art\n"
    facts = site.csv_facts(data, site.csv_problem(data, 2026, None))
    assert facts == {"check": "header", "columns": 4}


def test_verify_refuses_an_annual_csv_beside_a_monthly_statement(tmp_path, monkeypatch, capsys):
    """An annual export saved in a monthly statement's CSV place is a problem
    to Verify, as the monthly download refuses the same bytes (#305)."""
    from test_session_and_files import download, make_app, month_csv
    app = make_app(tmp_path, monkeypatch, month_csv("Oct 15 2026 12:00:00"))
    rec = download(app)
    csv = Path(rec["csv_path"])
    capsys.readouterr()
    app.cmd_verify()
    assert "0 problem(s)" in capsys.readouterr().out
    csv.write_bytes(annual_csv("Oct 15 2026 12:00:00"))
    app.cmd_verify()
    out = capsys.readouterr().out
    assert "BAD " + csv.name in out and "its header is not that of a statement" in out, out
    assert "1 problem(s)" in out
