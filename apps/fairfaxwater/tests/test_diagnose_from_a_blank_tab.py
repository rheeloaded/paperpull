"""Diagnose from the tab a run is handed when no Fairfax Water tab is open.

That tab is a new one of the run's own, still blank (App.page, tabs.pick).
Diagnose asks whether a tab may be read before it reads it (#453), and a
blank tab may not be, so Diagnose opens the portal first, as its read of
the list always did (fairfaxwater_site.collect_documents). Without that a
signed-in Diagnose with no tab open read nothing (review of #453).

No browser is started. The tab is a stand-in that goes where it is sent,
and the portal's pages are stood in for where the site layer reads them.
The account number, dates and amounts are made up.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import fairfaxwater_docs as app_mod
import fairfaxwater_site as site

ROWS = ["000000001234 07/14/2032 $ 91.68 08/14/2032 Paid View",
        "000000001234 04/14/2032 $ 88.10 05/14/2032 Paid View"]


class Tab:
    def __init__(self, url="about:blank"):
        self.url, self.went, self.on_billing = url, [], False

    def is_closed(self):
        return False

    def goto(self, url, **_how):
        self.went.append(url)
        self.url = url

    def wait_for_timeout(self, _ms):
        pass


@pytest.fixture
def portal(monkeypatch):
    """The signed-in portal: its home page has the left nav, whose Billing
    & Payment entry shows the Billing History grid."""
    def press_nav(page, label):
        assert label == "Billing & Payment"
        page.on_billing = site.is_safe_url(page.url)
        return page.on_billing
    monkeypatch.setattr(site, "_click_nav", press_nav)
    monkeypatch.setattr(site, "on_documents_page",
                        lambda page: site.is_safe_url(page.url) and page.on_billing)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda page: None)
    monkeypatch.setattr(site, "survey", lambda page, **_k: {"pages": [], "responses": []})
    monkeypatch.setattr(site, "expand_history", lambda page, until_year=None: len(ROWS))
    monkeypatch.setattr(site, "_row_texts", lambda page: list(ROWS))


def diagnosed(tmp_path, monkeypatch, tab):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"owner": "Dana Example", "output_dir": str(tmp_path / "out"),
                               "profile_dir": str(tmp_path / "profile"),
                               "cdp_url": "http://127.0.0.1:9",
                               "delay_min_seconds": 0, "delay_max_seconds": 0}), encoding="utf-8")
    app = app_mod.App(app_mod.build_parser().parse_args(["--diagnose", "--config", str(cfg)]))
    monkeypatch.setattr(app_mod.App, "page", lambda self: tab)
    app.cmd_diagnose()
    return json.loads((tmp_path / "out" / "Diagnostics" / "diagnose-documents.json")
                      .read_text(encoding="utf-8"))


def test_diagnose_from_the_runs_own_blank_tab_opens_the_portal_and_lists_the_bills(
        portal, tmp_path, monkeypatch, capsys):
    tab = Tab()
    info = diagnosed(tmp_path, monkeypatch, tab)
    assert "tab_not_read" not in info, info
    assert info["signed_out"] is False and info["collected"] == 2
    assert tab.went == [site.URLS["home"]] and tab.on_billing
    assert "did not read the open tab" not in capsys.readouterr().out


def test_a_tab_left_on_the_billing_page_is_read_where_it_is(portal, tmp_path, monkeypatch):
    tab = Tab(site.URLS["documents"])
    tab.on_billing = True
    info = diagnosed(tmp_path, monkeypatch, tab)
    assert info["collected"] == 2 and "tab_not_read" not in info
    assert tab.went == []


def test_a_portal_that_does_not_open_is_not_read(portal, tmp_path, monkeypatch, capsys):
    """The tab stays blank, a load that failed say, and a blank tab is not
    at an address this app reads."""
    tab = Tab()
    tab.goto = lambda url, **_how: tab.went.append(url)
    info = diagnosed(tmp_path, monkeypatch, tab)
    assert info["tab_not_read"] is True and "collected" not in info
    assert "did not read the open tab" in capsys.readouterr().out
