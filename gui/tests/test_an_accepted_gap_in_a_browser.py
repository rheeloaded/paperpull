"""An account's page accepts a gap a person knows cannot be filled, after
asking, and takes it back with Undo (#283).

These run the page's own script in Playwright's own headless Chromium,
against the real panel served on a free local port. Every setting and
folder is under a temp folder, no browser of the person's is started and no
app is run.
"""
import json
import socket
import sys
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
uvicorn = pytest.importorskip("uvicorn")
sync_api = pytest.importorskip("playwright.sync_api")


def _records(newest_days_ago, hole, count=8, every=30):
    out = {}
    newest = date.today() - timedelta(days=newest_days_ago)
    for i in range(count):
        if i == hole:
            continue
        d = (newest - timedelta(days=every * i)).isoformat()
        out["doc-%d" % i] = {"downloaded_ok": True, "state": "Completed", "date": d,
                             "pdf_filename": "Statements/%s Statement.pdf" % d, "updated_at": d}
    return out


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip("Playwright's own Chromium is not installed here, %s"
                        % str(e).strip().splitlines()[0])
        yield chromium
        chromium.close()


@pytest.fixture(scope="module")
def base():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    server = uvicorn.Server(uvicorn.Config(app_module.app, host="127.0.0.1", port=port,
                                           log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(600):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started, "the panel did not start"
    yield "http://127.0.0.1:%d" % port
    server.should_exit = True
    thread.join(10)


@pytest.fixture()
def gapped(tmp_path, monkeypatch):
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "settings"))
    monkeypatch.setattr(app_module, "_settings_path", lambda: tmp_path / "settings" / "settings.json")
    app_module._write_settings({"terms_accepted": app_module.TERMS_VERSION})
    root = tmp_path / "apps"
    monkeypatch.setenv("APPS_ROOT", str(root))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    app_module._RUNS.clear()
    folder = root / "Gapbank Statements"
    folder.mkdir(parents=True)
    (folder / "gapbank_docs.py").write_text("print('not run')\n", encoding="utf-8")
    (folder / "storage.py").write_text(
        'SPEC = AppSpec(\n    provider="Gapbank",\n    kind="DOCUMENT",\n)\n', encoding="utf-8")
    (folder / "config.json").write_text(json.dumps({"output_dir": "."}), encoding="utf-8")
    (folder / "progress.json").write_text(json.dumps(_records(5, hole=3)), encoding="utf-8")
    return folder


def _state():
    return next(r for r in app_module.account_rows())["state"]


def test_accept_asks_first_then_quiets_the_gap_and_undo_brings_it_back(browser, base, gapped):
    assert _state() == "gap"
    context = browser.new_context()
    try:
        tab = context.new_page()
        tab.goto(base + "/#/a/Gapbank%20Statements/primary")
        tab.wait_for_selector("text=Possible gaps")
        tab.locator("[data-do=gap-accept]").click()
        dialog = tab.locator("#dlg-gap")
        dialog.wait_for(state="visible")
        said = dialog.inner_text()
        assert "stops warning about this stretch of dates" in said
        assert "Nothing is deleted or downloaded" in said
        # Cancel writes nothing.
        dialog.locator("button[value=cancel]").click()
        assert not (gapped / app_module.ACCEPTED_GAPS_FILE).exists() and _state() == "gap"

        tab.locator("[data-do=gap-accept]").click()
        tab.locator("[data-do=gp-go]").click()
        tab.wait_for_selector("text=Accepted gaps")
        assert not dialog.is_visible()
        assert tab.locator("text=Possible gaps").count() == 0
        assert _state() == "current"
        assert (gapped / app_module.ACCEPTED_GAPS_FILE).exists()

        tab.locator("[data-do=gap-undo]").click()
        tab.wait_for_selector("text=Possible gaps")
        assert tab.locator("text=Accepted gaps").count() == 0
        assert _state() == "gap"
    finally:
        context.close()


def _two_series(folder):
    """Checking and Savings both missing the same statement, one window
    that two series share, as a run that failed part way leaves."""
    records = {}
    for account, summary in (("CHECKING *1111", "Checking Statement"), ("SAVINGS *2222", "Savings Statement")):
        for key, rec in _records(5, hole=3).items():
            records["%s-%s" % (account[:3], key)] = dict(rec, account=account, summary=summary)
    (folder / "progress.json").write_text(json.dumps(records), encoding="utf-8")


def _row():
    return next(r for r in app_module.account_rows())


def test_accept_on_a_shared_window_quiets_only_the_series_it_names(browser, base, gapped):
    _two_series(gapped)
    row = _row()
    assert row["state"] == "gap" and len(row["gaps"]) == 1 and row["gaps"][0]["count"] == 2
    context = browser.new_context()
    try:
        tab = context.new_page()
        tab.goto(base + "/#/a/Gapbank%20Statements/primary")
        tab.wait_for_selector("text=Possible gaps")
        savings = tab.locator("ul ul li", has_text="SAVINGS *2222")
        savings.locator("[data-do=gap-accept]").click(timeout=5000)
        dialog = tab.locator("#dlg-gap")
        dialog.wait_for(state="visible")
        lead = tab.locator("#gp-lead").inner_text()
        assert "SAVINGS *2222" in lead and "CHECKING" not in lead
        tab.locator("[data-do=gp-go]").click()
        tab.wait_for_selector("text=Accepted gaps")
        row = _row()
        assert row["state"] == "gap"
        assert [x["label"] for g in row["gaps"] for x in g["series"]] == ["CHECKING *1111 Checking Statement"]
        assert [x["label"] for g in row["accepted_gaps"] for x in g["series"]] == ["SAVINGS *2222 Savings Statement"]
        note = json.loads((gapped / app_module.ACCEPTED_GAPS_FILE).read_text(encoding="utf-8"))
        assert len(note) == 1 and "SAVINGS *2222" in next(iter(note))
        assert tab.locator("text=Possible gaps").count() == 1
    finally:
        context.close()
