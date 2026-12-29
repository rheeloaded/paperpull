"""Bank transactions takes some of a provider's accounts (#404).

The page lists the accounts of the provider chosen, none ticked, and says
what a file made of some of them holds. The panel's own page and the real
export tool run here, in Playwright's own headless Chromium on a free
local port, over made-up statements in a temp folder.
"""
import asyncio
import csv
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
import run_result  # noqa: E402

PARENT, CHILD = "Everyday (...1111)", "--Young & <Saver>"


def _bank(root, name, accounts):
    home = root / (name + " Statements")
    home.mkdir(parents=True)
    # An app of its own, so the page is the panel's and not its welcome.
    (home / "bank_docs.py").write_text("", encoding="utf-8")
    (home / "config.json").write_text(json.dumps({"output_dir": "."}), encoding="utf-8")
    records = {}
    with open(home / (name + " Document Index.csv"), "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=["Document Date", "Document Title", "PDF Full Path"])
        w.writeheader()
        for n, account in enumerate(accounts):
            (home / ("%d.pdf" % n)).write_bytes(b"%PDF not one that can be read")
            row = {"date": "2026-01-%02d" % (n + 1), "title": "Statement"}
            w.writerow({"Document Date": row["date"], "Document Title": row["title"],
                        "PDF Full Path": "%d.pdf" % n})
            records[str(n)] = dict(row, account=account, pdf_path="%d.pdf" % n)
    (home / "progress.json").write_text(json.dumps(records), encoding="utf-8")


@pytest.fixture()
def root(tmp_path, monkeypatch):
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "settings"))
    app_module._write_settings({"terms_accepted": app_module.TERMS_VERSION})
    apps = tmp_path / "apps"
    _bank(apps, "A Bank", [PARENT, CHILD, CHILD])
    _bank(apps, "B Bank", ["Only One"])
    monkeypatch.setenv("APPS_ROOT", str(apps))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    monkeypatch.setattr(app_module, "_LAST_EXPORT", None)
    return apps


def _made(root):
    return sorted(p.name for p in root.iterdir() if p.is_file() and not p.name.startswith("."))


async def _stream(**asked):
    return "".join([part async for part in app_module.api_export_transactions(**asked).body_iterator])


def test_the_panel_hands_the_tool_only_accounts_it_lists(root):
    pytest.importorskip("pdfplumber")
    got = app_module.api_export_transactions_accounts("a bank")
    assert "reason" not in got, got
    listed = got["accounts"]
    assert listed == [{"account": CHILD, "pdfs": 2, "recorded": True},
                      {"account": PARENT, "pdfs": 1, "recorded": True}]
    for asked in ({"provider": "A Bank", "account": [PARENT, "Gone"]},
                  {"provider": "A Bank", "account": [""]}, {"account": [PARENT]}):
        with pytest.raises(app_module.HTTPException) as refused:
            app_module.api_export_transactions(**asked)
        assert refused.value.status_code == 400
    assert _made(root) == []
    said = asyncio.run(_stream(provider="A Bank", csv="1", account=[CHILD, CHILD]))
    result = json.loads(said.split("event: result\ndata: ")[1].split("\n")[0])
    assert result["holds"][:2] == [
        "This file holds 1 of 2 accounts at A Bank.",
        CHILD + ": 0 transactions from 2 statements, 2 of which could not be read."]
    assert Path(result["path"]).parent == root


def test_why_the_accounts_could_not_be_read_names_no_path(root, monkeypatch):
    def broken(tool):
        raise PermissionError(13, "Permission denied", str(root / "progress.json"))
    monkeypatch.setattr(app_module, "_transactions_module", broken)
    assert app_module.api_export_transactions_accounts("A Bank") == {
        "accounts": [], "reason": "PermissionError while reading the records"}


def test_what_a_file_holds_is_taken_from_the_marked_line_alone():
    mark = run_result.new_mark()

    def line(said, with_mark=mark):
        return run_result.EXPORT_PREFIX + with_mark + " " + json.dumps({"path": "x", "holds": said})
    assert run_result.export_holds(line(["one", "two\nevent: done", 3, ""]), mark) == [
        "one", "two\\nevent: done"]
    assert run_result.export_holds(line(["one"], "0" * 32), mark) == []
    assert run_result.export_holds(line("one"), mark) == []


@pytest.fixture()
def tab(root):
    uvicorn = pytest.importorskip("uvicorn")
    sync_api = pytest.importorskip("playwright.sync_api")
    pytest.importorskip("pdfplumber")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app_module.app, host="127.0.0.1", port=port,
                                           log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, daemon=True)
    with sync_api.sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip("Playwright's own Chromium is not installed here, %s"
                        % str(e).strip().splitlines()[0])
        thread.start()
        for _ in range(600):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started, "the panel did not start"
        page = chromium.new_page()
        page.goto("http://127.0.0.1:%d/#/sheets" % port)
        page.wait_for_selector("#txprovider option[value='A Bank']", state="attached")
        yield page
        chromium.close()
        server.should_exit = True
        thread.join(10)


def test_the_page_offers_the_accounts_and_says_what_the_file_holds(tab, root):
    assert tab.is_hidden("#txaccounts")
    tab.select_option("#txprovider", "A Bank")
    tab.wait_for_selector("#txaccounts:not([hidden])")
    assert tab.locator("#txaccountlist label").all_inner_texts() == [
        CHILD + " (2 PDFs)", PARENT + " (1 PDF)"]
    assert "takes every account" in tab.inner_text("#txaccountnote")
    tab.check("input[name=txfmt][value=csv]", force=True)
    tab.locator("input[name=txaccount]").first.check()
    assert "only the account ticked" in tab.inner_text("#txaccountnote")
    tab.click("#txbuild")
    tab.wait_for_selector("#txholds")
    said = tab.locator("#txholds li").all_inner_texts()
    assert said[0] == "This file holds 1 of 2 accounts at A Bank."
    assert said[-1] == "Left out: %s." % PARENT
    assert len(_made(root)) == 1 and _made(root)[0].startswith("A Bank - ")

    # An account gone since the page was drawn makes no file, and is said.
    tab.evaluate("document.querySelector('input[name=txaccount]').value = 'Gone'")
    tab.click("#txbuild")
    tab.wait_for_selector("#txdone .bad")
    assert "not made" in tab.inner_text("#txdone") and len(_made(root)) == 1

    tab.select_option("#txprovider", "B Bank")
    tab.wait_for_selector("#txaccountnote:has-text('Only One')")
    assert tab.is_hidden("#txaccounts")
    tab.click("#txbuild")
    tab.wait_for_selector("#txdone b")
    assert "B Bank Transactions.csv" in _made(root) and tab.locator("#txholds").count() == 0
