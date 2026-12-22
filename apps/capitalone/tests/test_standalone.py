"""Synthetic checks for upstream-compatible browser setup and URL guards."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import capitalone_docs as docs
import capitalone_site as site


def test_the_document_search_logs_no_name_from_a_refusal(tmp_path, monkeypatch, caplog):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "June Price"}', encoding="utf-8")
    docs.load_config(config)
    monkeypatch.setattr(site, "_fetch_json", lambda *_: {
        "status": 403, "body": None, "text": "<p>June Price</p>"})

    with caplog.at_level("INFO", logger=site.log.name):
        assert site.search_documents(None, ["STATEMENT"]) == []
    assert "document search answered 403" in caplog.text
    assert "June" not in caplog.text and "Price" not in caplog.text


@pytest.mark.parametrize("request_kind", ["enterprise-search", "pdf-fetch"])
def test_a_refusal_log_masks_only_the_configured_owner(
        tmp_path, monkeypatch, caplog, request_kind):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "June Price"}', encoding="utf-8")
    docs.load_config(config)
    refusal = {"status": 403, "body": None, "text": "<p>Access denied for June Price</p>"}
    kind = "CARD_YEARLY_STATEMENT"

    with caplog.at_level("INFO", logger=site.log.name):
        if request_kind == "enterprise-search":
            monkeypatch.setattr(site, "_fetch_json", lambda *_: refusal)
            assert site.ease_search(None, "invented-ref", kind) == []
        else:
            monkeypatch.setattr(site.intake, "evaluate", lambda *_: refusal)
            assert site.fetch_pdf(None, kind, "invented-ref", {}) == (403, b"")

    assert "403" in caplog.text
    assert "<p>Access denied for [name] [name]</p>" in caplog.text
    assert "June" not in caplog.text and "Price" not in caplog.text


def test_diagnose_keeps_the_headings_field_when_the_owner_is_named_headings(
        tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "Headings Turner"}', encoding="utf-8")
    docs.load_config(config)
    app = docs.App.__new__(docs.App)
    app.stats = {}
    app.paths = SimpleNamespace(diagnostics=tmp_path)
    app.page = lambda: SimpleNamespace(url=site.URLS["documents"], title=lambda: "April Bill",
                                       screenshot=lambda **_: b"")
    monkeypatch.setattr(site, "goto_documents", lambda _: True)
    monkeypatch.setattr(site, "looks_signed_out", lambda _: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda _: None)
    monkeypatch.setattr(site, "collect_documents", lambda _: [])
    monkeypatch.setattr(site, "read_page_ui", lambda _: {"headings": ["April Bill"]})

    app.cmd_diagnose()

    assert "Rendered: headings=['aaaaa aaaa']" in capsys.readouterr().out
    report = json.loads((tmp_path / "diagnose-documents.json").read_text(encoding="utf-8"))
    assert report["rendered"]["headings"] == ["aaaaa aaaa"]


@pytest.mark.parametrize("url", ["http://myaccounts.capitalone.com/", "https://myaccounts.capitalone.com.example.org/",
    "https://myaccounts.capitalone.com" + "@" + "evil.example/", "https://myaccounts.capitalone.com:444/", "file:///example"])
def test_off_host_requests_are_refused(url):
    assert not site.is_safe_url(url)


def test_open_browser_uses_its_own_profile_and_upstream_launcher(tmp_path, monkeypatch):
    config = json.loads((Path(__file__).parents[1] / "config.example.json").read_text())
    assert config["profile_dir"] == "./browser-profile"
    assert config["cdp_url"] == "http://127.0.0.1:9247"
    assert "browser_profile_mode" not in config
    profile = tmp_path / "provider-profile"
    config["profile_dir"] = str(profile)
    captured = []
    monkeypatch.setattr(docs.browser_launcher, "open_signin_browser", lambda *a, **kw: captured.append((a, kw)) or "synthetic browser")
    app = docs.App.__new__(docs.App);app.config = config
    app.cmd_open_browser()
    args, kwargs = captured[0]
    assert args[0] == str(profile)
    assert str(args[1]) == "9247"
    assert kwargs["mode"] == "auto"
    assert site.is_safe_url(args[2])
