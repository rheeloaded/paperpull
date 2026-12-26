"""Locks in the facts that must not drift once an archive exists."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage
from paperpull_core import storage as core


def test_the_name_carries_the_date_and_the_insurers_number():
    core.set_filename_patterns(dict(storage.SPEC.config_defaults))
    record = {"summary": "2026-001"}
    assert str(storage.build_pdf_filename("2026-01-02", "2026-001", "", record=record)) == \
        "2026_01_02-Service settlement 2026-001.pdf"
    core.set_filename_patterns({})


def test_csv_filenames_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    assert paths.document_index_csv.name == "ottonova Document Index.csv"
    assert storage.SETTLEMENT_INDEX_NAME == "ottonova Settlement Index.csv"


def test_precreated_folders_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    paths.ensure()
    made = sorted(p.name for p in tmp_path.iterdir() if p.is_dir())
    assert made == ["Backups", "Diagnostics", "Leistungsabrechnungen", "Logs", "Manual Review"]


def test_the_orchestrator_imports():
    import importlib
    module = importlib.import_module("ottonova_docs")
    assert hasattr(module, "main") and hasattr(module, "App")


def test_the_key_an_archive_is_remembered_by_does_not_move():
    """A key that changes makes every saved document look new, and the whole
    history is downloaded again beside the copies already there."""
    import ottonova_docs
    doc = ottonova_docs.Document(category="Statement", date="2026-01-02",
                                 document_id="00000000-0000-0000-0000-000000000001")
    assert doc.key == "Statement:00000000-0000-0000-0000-000000000001"
