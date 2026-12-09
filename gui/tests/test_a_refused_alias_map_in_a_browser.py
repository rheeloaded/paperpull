"""A refused account_aliases map shows on the Documents page, in place of
the count of documents left to move, with no Preview or Move offered, and on
the File names page as its problem (#281).

Every run that saves or moves documents stops on such a map, so the panel
says why, by the entry's place and never by a name, and offers nothing that
would start one. The real panel is served on 127.0.0.1 and read in
Playwright's own Chromium, with one made-up statements install. Every
folder is a throwaway one under tmp_path.
"""
import json
import socket
import threading
import time

import pytest

app_module = pytest.importorskip("app")
uvicorn = pytest.importorskip("uvicorn")
sync_api = pytest.importorskip("playwright.sync_api")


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


REFUSED = {"x1234": "Card", "y5678": "card"}


@pytest.fixture()
def chase(tmp_path, monkeypatch):
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "settings"))
    monkeypatch.setattr(app_module, "_settings_path",
                        lambda: tmp_path / "settings" / "settings.json")
    app_module._write_settings({"terms_accepted": app_module.TERMS_VERSION})
    monkeypatch.setenv("APPS_ROOT", str(tmp_path / "apps"))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    d = tmp_path / "apps" / "Chase Statements"
    out = tmp_path / "out"
    (out / "Statement").mkdir(parents=True)
    d.mkdir(parents=True)
    (d / "chase_docs.py").write_text("", encoding="utf-8")
    (d / "storage.py").write_text('SPEC = AppSpec(provider="Chase", kind=DOCUMENT)\n',
                                  encoding="utf-8")
    (d / "config.example.json").write_text("{}", encoding="utf-8")
    pdf = out / "Statement" / "2026-02-28 Chase Checking.pdf"
    pdf.write_bytes(b"%PDF-1.4 x")
    (out / "progress.json").write_text(json.dumps({"0": {
        "date": "2026-02-28", "summary": "Checking", "category": "Statement",
        "account": "x1234", "state": "PDF Verified", "pdf_filename": pdf.name,
        "pdf_path": str(pdf)}}), encoding="utf-8")
    return d, out


def _config(d, out, aliases):
    cfg = {"output_dir": str(out), "filename_pattern": "{account}/{date} {kind}"}
    if aliases is not None:
        cfg["account_aliases"] = aliases
    (d / "config.json").write_text(json.dumps(cfg), encoding="utf-8")


def _documents(tab):
    tab.evaluate("() => openDocuments()")
    tab.wait_for_function("() => document.getElementById('dcpick').options.length > 0")
    tab.evaluate("async () => { await dcLoad(); }")
    return tab.evaluate("""(() => ({
        shown: !document.getElementById('dcleft').hidden,
        text: document.getElementById('dclefttext').textContent,
        actions: !document.getElementById('dcleftacts').hidden}))()""")


def _page(browser, base):
    tab = browser.new_page()
    errors = []
    tab.on("pageerror", lambda e: errors.append(str(e)))
    tab.goto(base + "/")
    tab.wait_for_function("() => typeof META !== 'undefined' && META && "
                          "Object.keys(META.apps || {}).length > 0")
    return tab, errors


def test_the_documents_page_says_a_refused_map_and_offers_no_move(browser, base, chase):
    d, out = chase
    _config(d, out, REFUSED)
    tab, errors = _page(browser, base)
    got = _documents(tab)
    assert got["shown"] and "Entry 2 of account_aliases" in got["text"], got
    assert "Card" not in got["text"] and "x1234" not in got["text"], got
    assert not got["actions"], "Preview and Move are offered under a refused map"
    assert not errors, errors
    tab.close()


def test_with_a_map_a_run_takes_the_page_says_nothing_of_it(browser, base, chase):
    d, out = chase
    _config(d, out, {"x1234": "Card"})
    tab, errors = _page(browser, base)
    got = _documents(tab)
    assert "account_aliases" not in got["text"], got
    assert got["actions"] or not got["shown"], got
    assert not errors, errors
    tab.close()


def test_the_file_names_page_says_a_refused_map(browser, base, chase):
    d, out = chase
    _config(d, out, REFUSED)
    tab, errors = _page(browser, base)
    tab.evaluate("() => openNames()")
    tab.evaluate("async () => { await loadNaming(); "
                 "document.getElementById('nmpattern').value = '{account}/{date} {kind}'; "
                 "await nmPreview(); }")
    shown, text = tab.evaluate("(() => { const e = document.getElementById('nmproblem'); "
                               "return [!e.hidden, e.textContent]; })()")
    assert shown and "Entry 2 of account_aliases" in text, text
    assert "Card" not in text and "x1234" not in text, text
    assert not errors, errors
    tab.close()
