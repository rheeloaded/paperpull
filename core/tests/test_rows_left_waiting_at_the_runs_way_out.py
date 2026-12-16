"""rows_left_waiting tries each ledger once on the way out and reports the rest.

Invented rows only; no provider contact.
"""
import csv

import pytest

from paperpull_core import shared_folder, storage

COLUMNS = ["Order", "Item"]


def row(item):
    return {"Order": "111-000", "Item": item}


def items(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [r["Item"] for r in csv.DictReader(f)]


@pytest.fixture
def refuse_append(monkeypatch):
    real = shared_folder.open_to_write
    refused = []

    def open_to_write(path, mode="w", *a, **k):
        if mode == "a":
            refused.append(path)
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, mode, *a, **k)

    monkeypatch.setattr(storage.shared_folder, "open_to_write", open_to_write)
    monkeypatch.setattr(storage.time, "sleep", lambda *_a: None)
    monkeypatch.setattr(storage, "_PERMISSION_IS_HELD", False, raising=False)
    return refused


def test_rows_left_waiting_reports_what_still_waits(tmp_path, refuse_append):
    ledger = storage.CsvFile(tmp_path / "Testco Order History.csv", COLUMNS)
    ledger._ensure_header()
    ledger._keep(
        [{"id": "01" * 4, "row": ledger._stored(row("Rake"))}],
        writing_from=None,
    )
    assert ledger.waiting_path.exists()
    left = storage.rows_left_waiting()
    assert left == [
        (ledger.path.name, 1, ledger.waiting_path.name),
    ]
    assert items(ledger.path) == []
    assert refuse_append, "rows_left_waiting tried to append before reporting"


def test_rows_left_waiting_is_empty_when_nothing_waits(tmp_path):
    ledger = storage.CsvFile(tmp_path / "Testco Order History.csv", COLUMNS)
    ledger.append_rows([row("Hose")])
    assert storage.rows_left_waiting() == []