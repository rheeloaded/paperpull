"""Rename holds names in a plan before any file takes them (unique_path `held`).

Two files headed for the same folder must not be numbered as if only the
disk mattered; names already given out in the same plan count as taken.
Invented names only.
"""
from pathlib import Path

from paperpull_core.storage import unique_path

NAME = "2026-09-23 Testco Computer Accessories Receipt.pdf"


def test_a_name_another_rename_in_the_same_plan_holds_is_not_reused(tmp_path):
    """A distinguisher would have been free on disk alone, but the plan
    already reserved that spelling for another row."""
    (tmp_path / NAME).write_bytes(b"%PDF-")
    held = {
        "2026-09-23 testco computer accessories receipt 114-2233445-6677889.pdf",
    }
    got = unique_path(
        tmp_path,
        NAME,
        distinguisher="114-2233445-6677889",
        held=held,
    )
    reserved = (
        "2026-09-23 Testco Computer Accessories Receipt 114-2233445-6677889.pdf"
    )
    assert got.name != reserved
    assert got.name.endswith(" (2).pdf")
    assert not got.exists()


def test_held_names_do_not_fire_when_nothing_is_reserved(tmp_path):
    """Negative control: the same distinguisher is used when `held` is empty."""
    (tmp_path / NAME).write_bytes(b"%PDF-")
    got = unique_path(
        tmp_path,
        NAME,
        distinguisher="114-2233445-6677889",
        held=(),
    )
    assert got.name == (
        "2026-09-23 Testco Computer Accessories Receipt 114-2233445-6677889.pdf"
    )


def test_two_planned_suffixes_leave_the_next_free(tmp_path):
    """When (2) is held as well as the base, the next file takes (3)."""
    (tmp_path / NAME).write_bytes(b"%PDF-")
    held = {
        NAME.lower(),
        "2026-09-23 testco computer accessories receipt (2).pdf",
    }
    got = unique_path(tmp_path, NAME, held=held)
    assert got.name == "2026-09-23 Testco Computer Accessories Receipt (3).pdf"