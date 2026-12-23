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


def test_the_document_search_logs_a_refusal_by_its_status_and_size_alone(
        tmp_path, monkeypatch, caplog):
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    docs.load_config(config)
    message = "Access denied. Email: holder@example.test. Account: 123456789."
    monkeypatch.setattr(site, "_fetch_json", lambda *_: {
        "status": 403, "body": None, "text": message})

    with caplog.at_level("INFO", logger=site.log.name):
        assert site.search_documents(None, ["STATEMENT"]) == []

    assert f"document search answered 403, {len(message)} characters" in caplog.text
    assert "holder@example.test" not in caplog.text and "123456789" not in caplog.text


@pytest.mark.parametrize("request_kind, owner, name", [
    ("enterprise-search", "June Price", "June Price"),
    ("pdf-fetch", "June Price", "June Price"),
    ("pdf-fetch", "Jose\u0301 Nu\u0301n\u0303ez", "José Núñez"),
    ("pdf-fetch", "José Núñez", "Jose\u0301 Nu\u0301n\u0303ez"),
])
def test_a_refusal_log_masks_only_the_configured_owner(
        tmp_path, monkeypatch, caplog, request_kind, owner, name):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"owner": owner}), encoding="utf-8")
    docs.load_config(config)
    refusal = {"status": 403, "body": None, "text": f"<p>Access denied for {name}</p>"}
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
    assert all(part not in caplog.text for part in name.split())


def test_a_failed_download_masks_the_owner_in_the_listed_title(tmp_path, monkeypatch, caplog):
    config = tmp_path / "config.json"
    config.write_text('{"owner": "June Price"}', encoding="utf-8")
    docs.load_config(config)
    monkeypatch.setattr(site, "listed_alike", lambda *_: [{"document_id": "test-id"}])
    monkeypatch.setattr(site, "fetch_pdf", lambda *_: (403, b""))

    with caplog.at_level("INFO", logger=site.log.name):
        assert site.download_document(
            None, "STATEMENT", "June Price Statement", "2031-02-04", "", "",
            tmp_path / "statement.pdf", document_id="test-id") == ("", "")

    assert "download answered 403 (0 bytes) for '[name] [name] Statement'" in caplog.text
    assert "June" not in caplog.text and "Price" not in caplog.text


def test_pilot_masks_the_owner_in_provider_document_text(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"owner": "June Price", "output_dir": str(tmp_path / "out")}),
                      encoding="utf-8")
    monkeypatch.setattr(docs.App, "_setup_logging", lambda _: None)
    app = docs.App(docs.build_parser().parse_args(["--config", str(config), "--pilot", "--dry-run"]))
    doc = docs.Document(title="June Price Statement", date="2031-02-04",
                        category="Statement", summary="June Price Statement")
    monkeypatch.setattr(app, "cmd_discover", lambda: None)
    monkeypatch.setattr(app, "_select", lambda **_: [doc])

    app.cmd_pilot()

    said = capsys.readouterr().out
    assert "Statement  [name] [name] Statement" in said
    assert "Title:  [name] [name] Statement" in said
    assert "June" not in said and "Price" not in said


@pytest.mark.parametrize("owner, directory", [("Headings Turner", "out"),
                                             ("June Price", "June Price")])
def test_diagnose_keeps_the_headings_field_and_masks_the_announced_path(
        tmp_path, monkeypatch, capsys, owner, directory):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"owner": owner}), encoding="utf-8")
    docs.load_config(config)
    app = docs.App.__new__(docs.App)
    app.stats = {}
    app.paths = SimpleNamespace(diagnostics=tmp_path / directory)
    app.paths.diagnostics.mkdir()
    app.page = lambda: SimpleNamespace(url=site.URLS["documents"], title=lambda: "April Bill",
                                       screenshot=lambda **_: b"")
    monkeypatch.setattr(site, "goto_documents", lambda _: True)
    monkeypatch.setattr(site, "looks_signed_out", lambda _: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda _: None)
    monkeypatch.setattr(site, "collect_documents", lambda _: [])
    monkeypatch.setattr(site, "read_page_ui", lambda _: {"headings": ["April Bill"]})

    app.cmd_diagnose()

    said = capsys.readouterr().out
    assert "Rendered: headings=['aaaaa aaaa']" in said
    path = app.paths.diagnostics / "diagnose-documents.json"
    assert f"Wrote {str(path).replace('June Price', '[name] [name]')}" in said
    report = json.loads(path.read_text(encoding="utf-8"))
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
