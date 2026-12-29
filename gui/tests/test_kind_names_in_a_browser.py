"""Your own names for each kind on the File names page (#300), typed once
for every provider, shown in the preview before they are saved, and never
renaming a file without a Rename preview made after the last save.

The real panel is served on 127.0.0.1 and read in Playwright's own
Chromium, with two made-up installs. Every folder is a throwaway one.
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


@pytest.fixture()
def installs(tmp_path, monkeypatch):
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "settings"))
    monkeypatch.setattr(app_module, "_settings_path",
                        lambda: tmp_path / "settings" / "settings.json")
    app_module._write_settings({"terms_accepted": app_module.TERMS_VERSION})
    monkeypatch.setenv("APPS_ROOT", str(tmp_path / "apps"))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    found = {}
    for folder, provider, kind, script, record in (
            ("Chase Statements", "Chase", "DOCUMENT", "chase_docs.py",
             {"date": "2026-02-28", "summary": "Checking", "category": "Statement",
              "pdf_filename": "2026-02-28 Chase Checking.pdf"}),
            ("Target Receipts", "Target", "RECEIPT", "target_receipts.py",
             {"purchase_date": "2026-03-09", "summary": "Coffee", "document_type": "Receipt",
              "pdf_filename": "2026-03-09 Target Coffee Receipt.pdf"})):
        d, out = tmp_path / "apps" / folder, tmp_path / "out" / folder
        d.mkdir(parents=True)
        out.mkdir(parents=True)
        (d / script).write_text("", encoding="utf-8")
        (d / "storage.py").write_text(
            "SPEC = AppSpec(provider=%r, kind=%s)\n" % (provider, kind), encoding="utf-8")
        (d / "config.example.json").write_text("{}", encoding="utf-8")
        (d / "config.json").write_text(json.dumps(
            {"output_dir": str(out), "filename_pattern": "{kind}/{date} {provider}"}),
            encoding="utf-8")
        (out / "progress.json").write_text(json.dumps({"0": record}), encoding="utf-8")
        found[folder] = d
    return found


@pytest.fixture()
def tab(browser, base, installs):
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/")
    page.wait_for_function("() => typeof META !== 'undefined' && META && "
                           "Object.keys(META.apps || {}).length > 1")
    page.evaluate("() => { location.hash = '#/names'; }")
    page.evaluate("() => { document.getElementById('view-names').hidden = false; openNames(); }")
    page.wait_for_function("() => NM && NMK.length")
    # The address and the call above each load the page, and the later answer
    # would empty a name typed before it came.
    page.wait_for_load_state("networkidle")
    chase = page.evaluate("() => Object.keys(META.apps).find(a => /chase/i.test(a))")
    page.evaluate("async a => { document.getElementById('nmapp').value = a; await loadNaming(); }",
                  chase)
    yield page
    page.close()
    assert not errors, errors


def _type(tab, kind, name):
    i = tab.evaluate("k => NMK.findIndex(r => r[0] === k)", kind)
    tab.fill('[data-nmk="%d"]' % i, name)


def _config(d):
    return json.loads((d / "config.json").read_text(encoding="utf-8"))


def test_names_are_previewed_then_saved_for_every_provider(tab, installs):
    _type(tab, "Statement", "Kontoauszüge")
    tab.wait_for_function("() => document.getElementById('nmname').textContent "
                          "=== 'Kontoauszüge/2026-02-28 Chase.pdf'")
    assert all("shared_kind_aliases" not in _config(d) for d in installs.values())
    tab.click('[data-do="nmk-save"]')
    tab.wait_for_function("() => document.getElementById('nmknote').textContent.startsWith('Saved')")
    assert all(_config(d)["shared_kind_aliases"] == {"Statement": "Kontoauszüge"}
               for d in installs.values())
    assert tab.is_visible("#nmoffer") and tab.is_disabled("#nmapplybtn")
    assert tab.evaluate("() => NM_OFFER.length") == 2


def test_a_kind_can_be_added_once(tab):
    before = tab.evaluate("() => NMK.length")
    for kind in ("Trade Confirmation", " trade  confirmation"):
        tab.fill("#nmknew", kind)
        tab.click('[data-do="nmk-add"]')
    assert tab.evaluate("() => NMK.length") == before + 1


def test_a_refused_name_is_said_and_stays_typed(tab, installs):
    _type(tab, "Statement", "a/b")
    tab.click('[data-do="nmk-save"]')
    tab.wait_for_function("() => document.getElementById('nmknote').textContent"
                          ".startsWith('The name for Statement cannot be used')")
    assert tab.evaluate("() => NMK[0][1]") == "a/b"
    assert not tab.is_visible("#nmoffer")
    assert all("shared_kind_aliases" not in _config(d) for d in installs.values())


def test_names_typed_stay_when_the_pattern_beside_them_is_saved(tab):
    _type(tab, "Statement", "Kontoauszüge")
    tab.evaluate("async () => { document.getElementById('nmpattern').value = '{date} {kind}'; "
                 "await nmSave(); }")
    assert tab.evaluate("() => [NMK[0][1], NMK_TYPED]") == ["Kontoauszüge", True]


def test_a_save_after_or_during_a_preview_needs_a_new_preview(tab):
    """Rename is never offered on a preview made under other names."""
    got = tab.evaluate("""async () => {
        const el = id => document.getElementById(id);
        let done = [];
        startRun = (r, action, opts) => { RUN.lines = ['1 file(s) would be renamed.'];
                                          done.push(opts.onDone); return true; };
        const out = [];
        const type = v => { NMK[0][1] = v; NMK_TYPED = true; };
        type('Eins'); await nmkSave();
        nmRename(false); done.shift()('0'); done.shift()('0');
        out.push(el('nmapplybtn').disabled);
        type('Zwei'); await nmkSave();
        out.push(el('nmapplybtn').disabled);
        nmRename(true); out.push(done.length);
        nmRename(false); done.shift()('0');
        type('Drei'); await nmkSave();
        done.shift()('0');
        out.push(el('nmapplybtn').disabled, done.length);
        nmRename(false); done.shift()('0'); done.shift()('0');
        nmRename(true);
        type('Vier'); await nmkSave();
        out.push(el('nmknote').textContent, NM.kinds.shared[0][1]);
        done.shift()('0'); done.shift()('0');
        await nmkSave();
        out.push(NM.kinds.shared[0][1]);
        return out;
    }""")
    assert got == [False, True, 0, True, 0, "Wait for the rename to finish, then save.",
                   "Drei", "Vier"], got
