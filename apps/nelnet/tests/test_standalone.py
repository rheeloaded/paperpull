"""Browser setup and the host guard, against nothing but invented values."""
import json
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nelnet_docs as docs
import nelnet_site as site


@pytest.mark.parametrize("url", [
    "http://nelnet.studentaid.gov/", "https://nelnet.studentaid.gov.example.org/",
    "https://nelnet.studentaid.gov" + "@" + "evil.example/",
    "https://nelnet.studentaid.gov:444/", "https://studentaid.gov/", "file:///example"])
def test_off_host_requests_are_refused(url):
    assert not site.is_safe_url(url)


def test_a_list_that_stopped_partway_is_kept_and_never_called_whole(tmp_path, monkeypatch, capsys):
    """What was listed before the stop is recorded, the run stops, and the
    listing stays noted as stopped, so no Resume calls the run finished."""
    from paperpull_core import listing
    config = json.loads((Path(__file__).parents[1] / "config.example.json").read_text())
    config.update({"owner": "Tester", "output_dir": str(tmp_path / "out")})
    (tmp_path / "config.json").write_text(json.dumps(config))
    app = docs.App(docs.build_parser().parse_args(["--discover", "--config", str(tmp_path / "config.json")]))
    failures = []
    monkeypatch.setattr(docs.App, "page", lambda self: object())
    monkeypatch.setattr(docs.App, "check_session", lambda self, page: None)
    monkeypatch.setattr(docs.App, "write_failure", lambda self, step, reason, *a, **kw: failures.append(reason))
    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    listed = [site.RawDoc(title="01/15/2024 Statement", date_text="2024-01-15")]

    def stopped(page):
        raise site.ListStopped("the rows stayed the same after its pager button was pressed", listed)
    monkeypatch.setattr(site, "collect_download_docs", stopped)
    from paperpull_core.run_reporting import ListNotRead
    with pytest.raises(ListNotRead):
        app.cmd_discover()
    assert [r["title"] for r in app.discovery.data.values()] == ["01/15/2024 Statement"]
    assert listing.last(app) == listing.STOPPED
    assert failures == ["the list stopped partway"]
    said = capsys.readouterr().out
    assert "stopped partway" in said and "Discovery complete" not in said


def test_open_browser_uses_its_own_profile_and_port(tmp_path, monkeypatch):
    config = json.loads((Path(__file__).parents[1] / "config.example.json").read_text())
    assert config["profile_dir"] == "./browser-profile"
    assert config["cdp_url"] == "http://127.0.0.1:9283"
    profile = tmp_path / "provider-profile"
    config["profile_dir"] = str(profile)
    captured = []
    monkeypatch.setattr(docs.browser_launcher, "open_signin_browser",
                        lambda *a, **kw: captured.append((a, kw)) or "synthetic browser")
    app = docs.App.__new__(docs.App)
    app.config = config
    app.cmd_open_browser()
    args, kwargs = captured[0]
    assert args[0] == str(profile)
    assert str(args[1]) == "9283"
    assert kwargs["mode"] == "auto"
    assert site.is_safe_url(args[2])


@pytest.mark.parametrize("mode", ["discover", "pilot", "all"])
def test_discovery_stops_with_a_partial_list(tmp_path, monkeypatch, mode):
    from unittest.mock import Mock
    from paperpull_core import listing, testkit

    app = testkit.receipt_app(docs, tmp_path, default_start_date="")
    page = Mock(**{"goto.side_effect": TimeoutError})
    app.page = lambda: page
    app.check_session = lambda page: None
    app.write_failure = lambda *args, **kwargs: None
    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    monkeypatch.setattr(site, "_collect_inbox", lambda page: [
        site.RawDoc(title="01/15/2024 Statement", date_text="2024-01-15")])

    testkit.check_partial_listing(app, mode)
    assert len(app.discovery.data) == 1
    assert listing.last(app) == listing.STOPPED


def test_an_account_without_tax_info_finishes_whole(tmp_path, monkeypatch):
    from paperpull_core import listing, testkit

    app = testkit.receipt_app(docs, tmp_path, default_start_date="")
    app.page = object
    app.check_session = lambda page: None
    monkeypatch.setattr(site, "goto_documents", lambda page: True)
    monkeypatch.setattr(site, "_collect_inbox", lambda page: [])
    monkeypatch.setattr(site, "_goto_tax", lambda page: False)

    app.cmd_discover(quiet=True)
    assert listing.last(app) == listing.COMPLETE


@pytest.mark.parametrize("status, signed_out, stopped", [(404, False, False), (200, False, False),
                                                         (503, False, True), (403, False, True),
                                                         (200, True, True)])
def test_tax_info_can_be_absent_on_a_signed_in_account(monkeypatch, status, signed_out, stopped):
    from unittest.mock import Mock

    page = Mock(url=site.TAX_URL)
    page.goto.return_value.status = status
    monkeypatch.setattr(site, "dismiss_overlay", lambda page: None)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: signed_out)
    monkeypatch.setattr(site, "detect_security_challenge", lambda page: None)
    monkeypatch.setattr(site, "_tax_forms", lambda page: {})
    if stopped:
        with pytest.raises(site.ListStopped):
            site._collect_tax(page)
    else:
        assert site._collect_tax(page) == []
