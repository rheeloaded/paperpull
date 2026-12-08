"""What a Hanseatic Postbox document is filed as, and which of them make a
Possible gap (#277, MelleD on 0.74.0). A Servicemitteilung is a message, named
without its number. The Postbox mixes notices with statements, so only the
statement kinds are a series the panel looks for gaps in."""
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
REPO = APP.parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(REPO / "tools"))

import storage  # noqa: E402  binds this provider's AppSpec
import hanseatic_docs as app_mod  # noqa: E402

status = pytest.importorskip("status")


def _app(tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0,
    }), encoding="utf-8")
    return app_mod.App(app_mod.build_parser().parse_args(["--discover", "--config", str(cfg)]))


def _filed(app, title):
    assert app._record_document({"title": title, "date": "2023-04-26",
                                 "document_id": "id-" + title}) == 1
    rec = next(r for r in app.discovery.data.values() if r["title"] == title)
    return rec["category"], rec["summary"]


@pytest.mark.parametrize("title", ["Servicemitteilung_48151623", "Servicemitteilung 48151623"])
def test_a_service_notice_is_a_message_named_without_its_number(tmp_path, title):
    app = _app(tmp_path)
    category, summary = _filed(app, title)
    assert (category, summary) == (storage.MESSAGE, "Servicemitteilung")
    name = str(app_mod.build_pdf_filename("2023-04-26", summary, ""))
    assert "48151623" not in name
    assert not re.search(r"\d{5,}", name)
    assert app.paths.folder_for(category).name == "Mitteilungen"


def test_a_notice_about_a_statement_is_a_message_too(tmp_path):
    app = _app(tmp_path)
    assert _filed(app, "Mitteilung zur Monatsabrechnung")[0] == storage.MESSAGE


@pytest.mark.parametrize("title, category, summary", [
    ("Monatsabrechnung 2026/10", storage.CARD, "Monatsabrechnung"),
    ("Kreditkartenabrechnung Oktober", storage.CARD, "Kreditkartenabrechnung"),
    ("Kontoauszug 10/2026", storage.STATEMENT, "Kontoauszug"),
    ("Jahressteuerbescheinigung 2025", storage.TAX, "Jahressteuerbescheinigung"),
    ("Willkommen bei Hanseatic", storage.OTHER, "Document"),
])
def test_the_other_kinds_file_as_before(tmp_path, title, category, summary):
    assert _filed(_app(tmp_path), title) == (category, summary)


def test_only_the_statement_kinds_are_a_series():
    assert tuple(storage.SPEC.gap_series) == (storage.STATEMENT, storage.CARD)
    assert status._gap_series(APP) == (storage.STATEMENT, storage.CARD)


def _records(category, summary, months, day=26):
    """One completed record a month, on the same day, for each month given
    as (year, month)."""
    out = {}
    for year, month in months:
        when = date(year, month, day)
        out["%s-%s" % (summary, when)] = {
            "date": when.isoformat(), "category": category, "summary": summary,
            "account": "", "downloaded_ok": True, "state": "completed",
            "updated_at": "2026-01-01T00:00:00"}
    return out


def _months(start, n, skip=()):
    year, month = start
    out = []
    for _ in range(n):
        if (year, month) not in skip:
            out.append((year, month))
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return out


HOLE = {(2023, 5), (2023, 6), (2023, 7), (2023, 8)}


def _install(tmp_path, records):
    """An install as the panel reads it, the app's own storage.py beside
    its records."""
    d = tmp_path / "hanseatic"
    d.mkdir()
    (d / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    (d / "storage.py").write_text((APP / "storage.py").read_text(encoding="utf-8"),
                                  encoding="utf-8")
    return d


@pytest.mark.parametrize("category, summary", [
    (storage.OTHER, "Document"), (storage.MESSAGE, "Servicemitteilung"),
])
def test_notices_on_the_same_day_each_month_make_no_gap(tmp_path, category, summary):
    """MelleD's panel said four documents look missing between April and
    September 2023, though the Postbox has no gap."""
    records = _records(category, summary, _months((2022, 10), 30, skip=HOLE))
    row = status.scan_install(_install(tmp_path, records))
    assert row["gaps"] == []
    assert row["documents"] == len(records)


def test_a_statement_series_with_a_hole_still_shows_its_gap(tmp_path):
    records = _records(storage.CARD, "Monatsabrechnung", _months((2022, 10), 30, skip=HOLE))
    records.update(_records(storage.OTHER, "Document", _months((2022, 10), 30), day=12))
    row = status.scan_install(_install(tmp_path, records))
    assert [(g["summary"], g["after"], g["before"], g["missing"]) for g in row["gaps"]] == [
        ("Monatsabrechnung", date(2023, 4, 26), date(2023, 9, 26), 4)]


@pytest.mark.parametrize("title, summary", [
    ("Ertragsmitteilung 2025", "Ertragsmitteilung"),
    ("Steuermitteilung 2025", "Steuermitteilung"),
    ("Steuerbescheinigung Mitteilung", "Steuerbescheinigung"),
    ("Jahressteuerbescheinigung Mitteilung 2025", "Jahressteuerbescheinigung"),
])
def test_tax_words_win_over_mitteilung(tmp_path, title, summary):
    assert _filed(_app(tmp_path), title) == (storage.TAX, summary)


def test_a_title_about_steering_is_no_tax_document(tmp_path):
    """Steuerung is not Steuer, so Kartensteuerung files as it did before."""
    assert _filed(_app(tmp_path), "Kartensteuerung in der App") == (storage.OTHER, "Document")
