"""The four known issues 0.74.0 shipped Hanseatic Bank with (#277).

A row opened again after an approval keeps its file when both opens deliver,
two downloads of one open leave the file saved before them alone, a row's
date is the end of the period it shows and is checked against the PDF, and
the Pilot report prints no document title. Invented rows, offline browser,
the page of test_one_open_one_file."""
import base64
import json
import sys
from pathlib import Path

from paperpull_core import testkit

sys.path.insert(0, str(Path(__file__).resolve().parent))

import hanseatic_site as site  # noqa: E402
import test_one_open_one_file as one_open  # noqa: E402
from test_one_open_one_file import (  # noqa: E402
    THREE, _completed, _each_file_holds_its_own_pdf, _run, _set_aside)

# The offline Postbox page of test_one_open_one_file, as a fixture here too.
bank = one_open.bank


def _progress(tmp_path):
    return json.loads((tmp_path / "out" / "progress.json").read_text(encoding="utf-8"))


def _kept(tmp_path):
    return sorted(f.name[:10] for f in (tmp_path / "out").rglob("*.pdf")
                  if "Manual Review" not in f.parts)


def _with_text(page, *lines):
    """Row A's PDF, now one whose text prints these lines."""
    data = base64.b64encode(testkit.text_pdf(list(lines))).decode()
    page.evaluate("(b64) => { PDFS[0] = b64; }", data)


# -- 1. A second open after an approval ---------------------------------------

def test_both_opens_of_a_row_opened_again_after_approval_keep_its_file(
        bank, tmp_path, monkeypatch, capsys):
    """B's held open finishes a second after the window ran out, so B is
    opened again, that open delivers at once and the held one after it. Both
    are B's. B's file is kept and the run goes on to C."""
    late = (site.DELIVERY_WINDOW_SECONDS + 1) * 1000
    page, _ = bank(held="held", late=late)
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert len(_each_file_holds_its_own_pdf(tmp_path)) == 3
    assert _set_aside(tmp_path) == []
    assert page.evaluate("window.opens") == 4
    assert page.evaluate("window.delivered") == [0, 1, 1, 2]
    assert "no open was waiting for" not in capsys.readouterr().out


def test_a_second_copy_whose_bytes_differ_is_a_stray_and_nothing_of_the_row_is_kept(
        bank, tmp_path, monkeypatch):
    """As above, but the held open of B hands over A's file, as a late copy
    of A would. It is not B's other copy, so nothing is kept for B, A's file
    stays, and C is never opened."""
    late = (site.DELIVERY_WINDOW_SECONDS + 1) * 1000
    page, _ = bank(held="held", late=late)
    page.evaluate("""() => {
        const own = deliver;
        let seen = 0;
        window.deliver = (i) => {
            if (i === 1 && ++seen === 2) {
                const keep = PDFS[1];
                PDFS[1] = PDFS[0];
                own(1);
                PDFS[1] = keep;
            } else {
                own(i);
            }
        };
    }""")
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") != 0
    _each_file_holds_its_own_pdf(tmp_path)
    assert _kept(tmp_path) == ["2026-11-03"]
    assert _completed(tmp_path) == ["2026-11-03"]
    assert page.evaluate("window.opens") == 3
    assert page.evaluate("window.delivered") == [0, 1, 1]


def test_a_third_download_for_a_row_opened_twice_still_stops_the_run(
        bank, tmp_path, monkeypatch):
    """B is opened again after approval and that open delivers twice, with
    the held open after them. Three downloads for two opens, so nothing is
    kept for B, A's file stays, and C is never opened."""
    late = (site.DELIVERY_WINDOW_SECONDS + 1) * 1000
    page, _ = bank(held="held", late=late, twice=300, twice_row=1)
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") != 0
    _each_file_holds_its_own_pdf(tmp_path)
    assert _kept(tmp_path) == ["2026-11-03"]
    assert "2026-11-02" not in _completed(tmp_path)
    assert page.evaluate("window.opens") == 3


# -- 2. TWO sends the previous file to review --------------------------------

def test_two_downloads_of_one_open_leave_the_file_saved_before_alone(
        bank, tmp_path, monkeypatch, capsys):
    """B delivers twice 300 ms apart. Nothing is saved for B and the run
    stops, and A's file, saved before B was opened, stays Completed."""
    page, _ = bank(twice=300, twice_row=1)
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") != 0
    assert _kept(tmp_path) == ["2026-11-03"]
    assert _set_aside(tmp_path) == []
    assert _completed(tmp_path) == ["2026-11-03"]
    assert page.evaluate("window.opens") == 2


# -- 3. The row date is unchecked ---------------------------------------------

def test_a_row_showing_a_period_files_under_its_end(bank, tmp_path, monkeypatch):
    page, _ = bank(rows=[["Kontoauszug", "01.10.2026 - 31.10.2026 03.11.2026"]])
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert _kept(tmp_path) == ["2026-10-31"]
    record = list(_progress(tmp_path).values())[0]
    assert record["date"] == "2026-10-31"
    assert record["period"] == "2026-10-01 to 2026-10-31"


def test_a_row_showing_one_date_files_under_it_as_before(bank, tmp_path, monkeypatch):
    page, _ = bank(rows=[THREE[0]])
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert _kept(tmp_path) == ["2026-11-03"]
    assert list(_progress(tmp_path).values())[0]["period"] == ""


def test_a_pdf_that_prints_none_of_the_rows_dates_goes_to_manual_review(
        bank, tmp_path, monkeypatch, capsys):
    page, _ = bank(rows=[THREE[0]])
    _with_text(page, "Hanseatic Bank Kontoauszug", "Kontoauszug vom 15.06.2026",
               "Seite 1 von 1, Buchungen im angegebenen Zeitraum")
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 1
    assert _kept(tmp_path) == []
    assert _set_aside(tmp_path) == ["2026-11-03"]
    record = list(_progress(tmp_path).values())[0]
    assert record["state"] == "Needs Manual Review"
    assert not record["downloaded_ok"]
    assert "date" in capsys.readouterr().out


def test_a_pdf_that_prints_the_rows_date_in_words_is_kept(bank, tmp_path, monkeypatch):
    page, _ = bank(rows=[THREE[0]])
    _with_text(page, "Hanseatic Bank Kontoauszug", "Hamburg, 3. November 2026",
               "Seite 1 von 1, Buchungen im angegebenen Zeitraum")
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert _completed(tmp_path) == ["2026-11-03"]


def test_a_pdf_that_prints_the_month_its_title_names_is_kept(bank, tmp_path, monkeypatch):
    page, _ = bank(rows=[["Kontoauszug 10/2026", "01.11.2026"]])
    _with_text(page, "Hanseatic Bank Kontoauszug", "Abrechnung fuer Oktober 2026",
               "Seite 1 von 1, Buchungen im angegebenen Zeitraum")
    assert _run(page, tmp_path, monkeypatch, "--all", "--yes") == 0
    assert _completed(tmp_path) == ["2026-11-01"]


# -- 4. Pilot prints titles -----------------------------------------------------

def test_the_pilot_report_prints_no_document_title(bank, tmp_path, monkeypatch, capsys):
    page, _ = bank(rows=[["Kontoauszug Beispielname", "03.11.2026"]])
    assert _run(page, tmp_path, monkeypatch, "--pilot") == 0
    out = capsys.readouterr().out
    assert "PILOT RESULTS" in out and "Kontoauszug" in out
    assert "Beispielname" not in out
    for log in (tmp_path / "out").rglob("*.log"):
        assert "Beispielname" not in log.read_text(encoding="utf-8", errors="replace")
