"""Move edge cases found in the reviews of #376 (#410).

The runs go through the synthetic brokerage of test_one_filing_root.py. Every
folder is a throwaway one under tmp_path, and every name is invented.
"""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from paperpull_core import storage  # noqa: E402
from test_kind_filename_patterns import YEARLY, clean_naming_state  # noqa: E402,F401
from test_one_filing_root import Filing, named  # noqa: E402

NO_LISTING = pytest.mark.skipif(
    os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a folder this user may not list")


def in_an_archive_with_kind_folders(tmp_path, monkeypatch) -> Filing:
    app = Filing(tmp_path)
    docs = app.docs
    app.layout(docs / "Archive", kind_folders=True)
    app.filed(monkeypatch, "a")
    assert app.where() == {"a": named("docs/Archive/Statements/2025")}
    return app


@pytest.mark.parametrize("list_written", [False, True])
def test_a_move_up_to_the_parent_that_switches_kind_folders_off_leaves_nothing_behind(
        tmp_path, monkeypatch, list_written):
    app = in_an_archive_with_kind_folders(tmp_path, monkeypatch)
    app.layout(tmp_path / "docs")
    assert not app.paths.filed_flat_json.exists()
    if list_written:
        # As an earlier version wrote it, the archive's file among them.
        app.paths.filed_flat_json.write_text(json.dumps(
            {"files": [list(app.paths._digest(app.path_of("a")))]}), encoding="utf-8")
    app.ran(monkeypatch, "1")
    assert app.where() == {"a": named("docs/2025")}
    app.ran(monkeypatch)
    assert app.where() == {"a": named("docs/2025")}


@pytest.mark.parametrize("noted", [True, False])
def test_a_flat_archive_named_after_a_kind_moves_up_to_the_parent(tmp_path, monkeypatch, noted):
    app = Filing(tmp_path)
    app.layout(tmp_path / "docs" / "Statements")
    app.filed(monkeypatch, "a")
    app.filed(monkeypatch, "t", category="Tax Document", date="2025-02-15")
    if not noted:
        app.forget_roots()
    app.layout(tmp_path / "docs")
    app.ran(monkeypatch, "1")
    there = {"a": named("docs/2025"), "t": named("docs/2025", "Tax Document", "2025-02-15")}
    assert app.where() == there
    app.ran(monkeypatch)
    assert app.where() == there


@pytest.mark.parametrize("noted", [True, False])
def test_a_flat_archive_named_after_a_kind_moves_into_kind_folders_elsewhere(
        tmp_path, monkeypatch, noted):
    app = Filing(tmp_path)
    app.layout(tmp_path / "docs" / "Statements")
    app.filed(monkeypatch, "a")
    if not noted:
        app.forget_roots()
    app.layout(tmp_path / "Elsewhere")
    app.ran(monkeypatch, "1")
    assert app.where() == {"a": named("Elsewhere/2025")}


@NO_LISTING
@pytest.mark.parametrize("name_taken", [False, True])
def test_a_move_into_a_folder_that_cannot_be_listed(tmp_path, monkeypatch, name_taken):
    app = Filing(tmp_path)
    app.layout(tmp_path / "docs")
    app.download("a")
    folder = tmp_path / "docs" / "2025"
    folder.mkdir()
    other = folder / "2025-01-31 Statement.pdf"
    if name_taken:
        other.write_bytes(b"%PDF-1.4 somebody else's")
    folder.chmod(0o300)
    try:
        code, said = app.run(monkeypatch, "1")
    finally:
        folder.chmod(0o700)
    assert code == 0, said
    app.follows()
    if name_taken:
        assert other.read_bytes() == b"%PDF-1.4 somebody else's"
        assert app.where() == {"a": "docs/2025/2025-01-31 Statement (2).pdf"}
    else:
        assert app.where() == {"a": named("docs/2025")}
