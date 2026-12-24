"""Locks in the facts that must not drift once an archive exists."""
import json
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
sys.path.insert(0, str(APP.parents[1] / "tools"))

import storage

status = pytest.importorskip("status")


def test_provider_string_is_unchanged():
    """This string is embedded in every PDF filename."""
    storage.set_filename_owner("")
    assert storage.build_pdf_filename("2026-01-02", "thing", "Statement") == \
        "2026-01-02 Scalable Capital Thing Statement.pdf"


def test_csv_filenames_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    assert paths.document_index_csv.name == "Scalable Capital Document Index.csv"


def test_precreated_folders_are_unchanged(tmp_path):
    paths = storage.Paths(tmp_path)
    paths.ensure()
    made = sorted(p.name for p in tmp_path.iterdir() if p.is_dir())
    assert made == ["Backups", "Diagnostics", "Kontoauszuege",
                    "Kreditkartenabrechnungen", "Logs", "Manual Review",
                    "Steuerbescheinigungen", "Wertpapierdokumente"]


def test_every_declared_route_resolves(tmp_path):
    paths = storage.Paths(tmp_path)
    for key in storage.SPEC.routes:
        assert paths.folder_for(key).is_dir()


def test_the_orchestrator_imports():
    import importlib
    module = importlib.import_module("scalable_docs")
    assert hasattr(module, "main") and hasattr(module, "App")


@pytest.mark.parametrize("category, gaps", [
    (storage.SECURITIES, 0), (storage.TAX, 0), (storage.STATEMENT, 1)])
def test_only_statements_raise_a_possible_gap(tmp_path, category, gaps):
    """A savings plan's confirmations, one a month with a month missing, are
    no gap a run over the mailbox could fill, or settle by not filling it."""
    (tmp_path / "storage.py").write_text((APP / "storage.py").read_text(encoding="utf-8"),
                                         encoding="utf-8")
    (tmp_path / "progress.json").write_text(json.dumps({
        "id:%d" % month: {"date": "2023-%02d-05" % month, "category": category, "summary": "Beispiel",
                          "account": "Portfolio 1M5N", "downloaded_ok": True, "state": "Completed"}
        for month in range(1, 10) if month != 5}), encoding="utf-8")
    assert len(status.scan_install(tmp_path)["gaps"]) == gaps
