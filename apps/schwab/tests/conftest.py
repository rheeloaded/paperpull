"""Shared setup for Schwab command tests without a live browser."""
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import storage as core_storage
import schwab_docs as docs
import schwab_site as site


@pytest.fixture
def schwab_app(tmp_path, monkeypatch):
    for name in ("_SPEC", "_FILENAME_PATTERN", "_PATTERN_OWNER", "_FILENAME_OWNER"):
        monkeypatch.setattr(core_storage, name, getattr(core_storage, name))
    config = json.loads((Path(docs.__file__).parent / "config.example.json")
                        .read_text(encoding="utf-8"))
    out = tmp_path / "out"
    config.update({
        "owner": "Test Owner", "output_dir": str(out),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "delay_min_seconds": 0, "delay_max_seconds": 0, "default_start_date": "",
    })
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps(config), encoding="utf-8")
    page = SimpleNamespace(url=site.URLS["documents"])
    monkeypatch.setattr(docs.App, "page", lambda app: page)
    monkeypatch.setattr(docs.App, "_on_its_site", lambda app: page)
    monkeypatch.setattr(docs.App, "check_session", lambda *_a, **_kw: None)
    monkeypatch.setattr(site, "ensure_statements", lambda page: True)
    monkeypatch.setattr("time.sleep", lambda *_a, **_kw: None)
    return cfg, out


@pytest.fixture
def blank_pdf() -> bytes:
    from pypdf import PdfWriter
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue().ljust(4000, b" ")
