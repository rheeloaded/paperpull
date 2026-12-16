"""atomic_write_text must not replace a file another program holds.

A ledger or progress file left open in Excel must keep its last good
contents when a write gives up. Synthetic paths only.
"""
import os

import pytest

from paperpull_core import storage


def test_a_locked_file_keeps_its_text_and_no_stray_temp_files(tmp_path, monkeypatch):
    path = tmp_path / "Testco Document Index.csv"
    path.write_text("before\n", encoding="utf-8")
    real = os.replace

    def replace(src, dst, *args, **kwargs):
        if os.path.normcase(str(dst)) == os.path.normcase(str(path)):
            raise PermissionError(13, "file is open", str(dst))
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(storage.time, "sleep", lambda *_a: None)
    with pytest.raises(PermissionError):
        storage.atomic_write_text(path, "after\n", tries=2)
    assert path.read_text(encoding="utf-8") == "before\n"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Testco Document Index.csv"]


def test_atomic_write_does_not_skip_a_free_file(tmp_path):
    """Negative control: a file that is not held is replaced whole."""
    path = tmp_path / "progress.json"
    storage.atomic_write_text(path, '{"a": 1}\n')
    storage.atomic_write_text(path, '{"b": 2}\n')
    assert path.read_text(encoding="utf-8") == '{"b": 2}\n'