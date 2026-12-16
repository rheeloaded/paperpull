"""The account state says when the listing note marks the list as not read whole.

The page's notice about older years reads it, so a later successful run over
some dates does not clear the notice while the note still says the list was
not read whole. It is read-only, is for the notice only, never changes a run,
and anything that cannot be read is false.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")


def note(tmp_path, content):
    path = tmp_path / "last-listing.json"
    if content is not None:
        path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("content, unread", [
    ({"complete": True, "at": "2026-12-01T00:00:00"}, False),
    ({"complete": False, "at": "2026-12-01T00:00:00"}, True),
    (None, False),
    ("not json {", False),
    ("[]", False),
    ({}, False),
    ({"complete": "no"}, False),
    ({"complete": False, "scoped": True, "before": True}, False),
    ({"complete": False, "scoped": True, "before": False}, True),
    ({"complete": False, "scoped": True, "before": None}, False),
], ids=["whole", "not whole", "missing", "malformed", "not a note", "empty", "odd complete",
        "scoped stop over whole", "scoped stop over not whole", "scoped stop over nothing"])
def test_the_note_says_whether_older_years_are_unread(tmp_path, content, unread):
    assert app_module._older_unread(note(tmp_path, content)) is unread


def test_the_note_is_opened_once_by_the_guarded_reader_and_never_again(tmp_path, monkeypatch):
    """A second plain read of the same file could block on a pipe."""
    note(tmp_path, {"complete": False, "at": "2026-12-01T00:00:00"})
    opened = []
    real = app_module._read_json
    monkeypatch.setattr(app_module, "_read_json", lambda p: opened.append(p) or real(p))
    plain = Path.read_text

    def refuse(self, *args, **kwargs):
        if self.name == "last-listing.json":
            raise AssertionError("opened a second time")
        return plain(self, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", refuse)
    monkeypatch.setattr(app_module.server_mode, "read_text", lambda p, *a, **k: json.dumps(
        {"complete": False, "at": "2026-12-01T00:00:00"}))
    assert app_module._older_unread(tmp_path) is True
    assert opened == [tmp_path / "last-listing.json"]


@pytest.mark.parametrize("content, unread", [
    (None, True), ("not json {", True), ({}, True),
    ({"complete": True, "at": "x"}, False), ({"complete": False, "at": "x"}, True)],
    ids=["no note", "malformed note", "a note that says nothing", "whole beats the mark", "not whole"])
def test_the_old_mark_is_a_list_that_stopped_when_no_note_says_otherwise(tmp_path, content, unread):
    note(tmp_path, content)
    (tmp_path / ".discovery-unfinished").write_text("", encoding="utf-8")
    assert app_module._older_unread(tmp_path) is unread


def test_a_note_that_cannot_be_read_is_false_not_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "_read_json", lambda p: (_ for _ in ()).throw(OSError("no")))
    assert app_module._older_unread(tmp_path) is False


def test_the_state_of_an_account_carries_the_field(tmp_path, monkeypatch):
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    meta = {"name": "Shop Docs", "dir": str(tmp_path), "script": "shop_docs.py", "python": "py",
            "login_flag": "--login", "accounts": ["primary"]}
    note(tmp_path, {"complete": False, "at": "2026-12-01T00:00:00"})
    row = app_module._account_row(None, {}, "Shop Docs", meta, "Shop", "statements", "shop_docs", "primary")
    assert row["older_unread"] is True
    note(tmp_path, {"complete": True, "at": "2026-12-01T00:00:00"})
    row = app_module._account_row(None, {}, "Shop Docs", meta, "Shop", "statements", "shop_docs", "primary")
    assert row["older_unread"] is False


def test_a_linked_old_mark_is_not_a_mark(tmp_path):
    """A link to a file outside the account must not tell whether that file exists."""
    outside = tmp_path / "outside.txt"
    outside.write_text("", encoding="utf-8")
    root = tmp_path / "account"
    root.mkdir()
    try:
        (root / ".discovery-unfinished").symlink_to(outside)
    except OSError:
        pytest.skip("no links here")
    assert app_module._older_unread(root) is False
    (root / ".discovery-unfinished").unlink()
    (root / ".discovery-unfinished").write_text("", encoding="utf-8")
    assert app_module._older_unread(root) is True
