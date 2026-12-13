"""Locks in the facts that must not drift once an archive exists."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage
from paperpull_core import storage as core


def test_the_name_carries_the_date_and_the_insurers_number():
    core.set_filename_patterns(dict(storage.SPEC.config_defaults))
    record = {"store_info": "Service settlement", "order_number": "2026-001"}
    assert str(storage.build_pdf_filename("2026-01-02", "Service settlement", "", record=record)) == \
        "2026_01_02-Service settlement 2026-001.pdf"
    core.set_filename_patterns({})


def test_csv_filenames_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    assert paths.document_index_csv.name == "ottonova Document Index.csv"
    assert paths.settlement_index_csv.name == "ottonova Settlement Index.csv"


def test_precreated_folders_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    paths.ensure()
    made = sorted(p.name for p in tmp_path.iterdir() if p.is_dir())
    assert made == ["Backups", "Diagnostics", "Leistungsabrechnungen", "Logs", "Manual Review"]


def test_the_orchestrator_imports():
    import importlib
    module = importlib.import_module("ottonova_docs")
    assert hasattr(module, "main") and hasattr(module, "App")
