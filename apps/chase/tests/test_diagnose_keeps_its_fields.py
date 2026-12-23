"""Diagnose keeps its field names when they overlap the owner's name."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import chase_docs as docs
import chase_site as site


def test_diagnose_keeps_the_documents_page_field(tmp_path, monkeypatch):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Morgan Page"}', encoding="utf-8")
    docs.load_config(config)
    app = docs.App.__new__(docs.App)
    app.stats = {}
    app.paths = SimpleNamespace(diagnostics=tmp_path)
    page = SimpleNamespace(url="https://secure.chase.com/", title=lambda: "Morgan Page",
                           locator=lambda _: SimpleNamespace(count=lambda: 0),
                           get_by_role=lambda _: SimpleNamespace(count=lambda: 0),
                           screenshot=lambda **_: b"")
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(site, "goto_documents", lambda _: True)
    monkeypatch.setattr(site, "looks_signed_out", lambda _: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda _: None)
    for name in ("expand_all", "scroll_full_page", "collect_documents", "describe_selects",
                 "card_accordions", "year_options", "probe_api"):
        monkeypatch.setattr(site, name, lambda _: [])
    for name in ("account_select", "year_select"):
        monkeypatch.setattr(site, name, lambda _: (None, []))
    monkeypatch.setattr(site, "probe_statements_api", lambda _: {
        "fields": {"page": {"present": 1, "empty": 0, "distinct_sample": []}}})

    app.cmd_diagnose()

    report = json.loads((tmp_path / "diagnose-documents.json").read_text(encoding="utf-8"))
    assert report["documents_page_found"] is True
    assert report["title"] == "aaaaaa aaaa"
    assert set(report["statements_api"]["fields"]) == {"aaaa"}
