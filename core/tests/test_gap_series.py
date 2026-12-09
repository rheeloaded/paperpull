"""An app can say which of its kinds are a regular series, and only those
are looked at for a Possible gap (#277). Hanseatic Bank's Postbox mixes
notices with statements, and its notices, posted around the same day each
month, read as a monthly series with holes in it. An app that says nothing
keeps every kind a series, as before.

tools/status.py reads the declaration from an install's storage.py without
running it, so each app's declaration is held here to its imported AppSpec.
"""
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from paperpull_core import storage as core_storage
from paperpull_core.spec import AppSpec

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

status = pytest.importorskip("status")

APPS = sorted(p.parent for p in (REPO / "apps").glob("*/storage.py"))
IDS = [a.name for a in APPS]


def _monthly(category, summary, skip=(), n=24, day=26):
    out = {}
    year, month = 2022, 1
    for _ in range(n):
        if (year, month) not in skip:
            when = date(year, month, day).isoformat()
            out["%s %s" % (summary, when)] = {
                "date": when, "category": category, "summary": summary, "account": "",
                "downloaded_ok": True, "updated_at": "2026-01-01T00:00:00"}
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return out


HOLE = {(2023, 5), (2023, 6), (2023, 7), (2023, 8)}

DECLARED = '''
from paperpull_core.spec import AppSpec, DOCUMENT
STATEMENT = "Statement"
CARD = "Credit Card Statement"
SPEC = AppSpec(
    provider="Example Bank",
    kind=DOCUMENT,
    gap_series=(STATEMENT, CARD),
)
'''

UNDECLARED = '''
SPEC = AppSpec(
    provider="Example Bank",
    kind=DOCUMENT,
)
'''


def _install(tmp_path, records, src):
    d = tmp_path / "bank"
    d.mkdir()
    (d / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    if src is not None:
        (d / "storage.py").write_text(src, encoding="utf-8")
    return d


def test_a_kind_outside_the_declared_series_makes_no_gap(tmp_path):
    records = _monthly("Other Document", "Document", skip=HOLE)
    assert status.scan_install(_install(tmp_path, records, DECLARED))["gaps"] == []


@pytest.mark.parametrize("src", [UNDECLARED, None], ids=["no declaration", "no storage.py"])
def test_an_app_that_declares_nothing_keeps_every_kind_a_series(tmp_path, src):
    records = _monthly("Other Document", "Document", skip=HOLE)
    gaps = status.scan_install(_install(tmp_path, records, src))["gaps"]
    assert [(g["after"], g["before"], g["missing"]) for g in gaps] == [
        (date(2023, 4, 26), date(2023, 9, 26), 4)]


def test_a_declared_series_still_shows_its_gap(tmp_path):
    records = _monthly("Credit Card Statement", "Monatsabrechnung", skip=HOLE)
    gaps = status.scan_install(_install(tmp_path, records, DECLARED))["gaps"]
    assert [(g["summary"], g["missing"]) for g in gaps] == [("Monatsabrechnung", 4)]


def test_find_gaps_without_series_is_unchanged():
    records = list(_monthly("Other Document", "Document", skip=HOLE).values())
    assert len(status.find_gaps(records, "DOCUMENT")) == 1
    assert len(status.find_gaps(records, "DOCUMENT", series=())) == 1
    assert status.find_gaps(records, "DOCUMENT", series=("Statement",)) == []


@pytest.mark.parametrize("src, expected", [
    ('SPEC = AppSpec(gap_series=("Statement",))', ("Statement",)),
    ('A = "Statement"\nSPEC = AppSpec(gap_series=[A, "Bill"])', ("Statement", "Bill")),
    # Anything not read for certain is no declaration, never a guess.
    ('SPEC = AppSpec(gap_series=KINDS)', ()),
    ('SPEC = AppSpec(gap_series=(missing_name,))', ()),
    ('SPEC = AppSpec(gap_series=(1,))', ()),
    ('SPEC = AppSpec(', ()),
    ('', ()),
])
def test_the_declaration_is_read_from_source(tmp_path, src, expected):
    (tmp_path / "storage.py").write_text(src, encoding="utf-8")
    assert status._gap_series(tmp_path) == expected


def test_the_spec_takes_a_tuple_of_categories():
    spec = AppSpec(provider="Example", project_dir=REPO, gap_series=["Statement"])
    assert spec.gap_series == ("Statement",)
    assert AppSpec(provider="Example", project_dir=REPO).gap_series == ()


@pytest.fixture
def loaded(monkeypatch):
    for name in ("_SPEC", "_FILENAME_PATTERN", "_PATTERN_OWNER", "_FILENAME_OWNER"):
        monkeypatch.setattr(core_storage, name, getattr(core_storage, name))

    def load(app: Path):
        found = importlib.util.spec_from_file_location("_gap_series_of_%s" % app.name,
                                                       app / "storage.py")
        module = importlib.util.module_from_spec(found)
        found.loader.exec_module(module)
        return module.SPEC
    return load


@pytest.mark.parametrize("app", APPS, ids=IDS)
def test_status_reads_what_every_app_declares(app, loaded):
    """A declaration status.py cannot read from source would be lost to the
    panel, and every kind would be a series again."""
    spec = loaded(app)
    assert status._gap_series(app) == tuple(spec.gap_series)
    routed = set(spec.routes)
    assert set(spec.gap_series) <= routed, "a declared series kind no route files"
