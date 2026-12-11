"""The sign-in browser in the real panel (#302).

Settings shows Automatic and the brands installed here, says before saving
that a new choice costs a sign-in, and writes the choice into each config.
An account's More menu offers its own choice, Same as Settings first. The
real panel is served on 127.0.0.1 and read in Playwright's own Chromium,
with one made-up statements install. Every folder is a throwaway one under
tmp_path.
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
def chase(tmp_path, monkeypatch):
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "settings"))
    monkeypatch.setattr(app_module, "_settings_path",
                        lambda: tmp_path / "settings" / "settings.json")
    app_module._write_settings({"terms_accepted": app_module.TERMS_VERSION})
    monkeypatch.setenv("APPS_ROOT", str(tmp_path / "apps"))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    from paperpull_core import browser as core_browser
    monkeypatch.setattr(core_browser, "installed_brands", lambda: ["edge", "chrome", "brave"])
    monkeypatch.setattr(core_browser, "debug_port_holder", lambda port, timeout=1.5: None)
    d = tmp_path / "apps" / "Chase Statements"
    d.mkdir(parents=True)
    (d / "chase_docs.py").write_text("", encoding="utf-8")
    (d / "storage.py").write_text('SPEC = AppSpec(provider="Chase", kind=DOCUMENT)\n',
                                  encoding="utf-8")
    (d / "config.example.json").write_text("{}", encoding="utf-8")
    (d / "config.json").write_text(json.dumps({"output_dir": str(tmp_path / "out"),
                                               "cdp_url": "http://127.0.0.1:9471"}),
                                   encoding="utf-8")
    return d


def _page(browser, base):
    tab = browser.new_page()
    errors = []
    tab.on("pageerror", lambda e: errors.append(str(e)))
    tab.goto(base + "/")
    tab.wait_for_function("() => typeof META !== 'undefined' && META && "
                          "Object.keys(META.apps || {}).length > 0")
    return tab, errors


def _pick(tab, select, value):
    """Choose an option as a person does, the change it fires included."""
    tab.evaluate("""([id, v]) => { const el = document.getElementById(id); el.value = v;
        el.dispatchEvent(new Event('change', {bubbles: true})); }""", [select, value])


def _browser_of(d):
    return json.loads((d / "config.json").read_text(encoding="utf-8")).get("browser")


def test_settings_offers_automatic_and_the_brands_here_and_saves(browser, base, chase):
    tab, errors = _page(browser, base)
    tab.evaluate("async () => { await openBrowserChoice(); }")
    got = tab.evaluate("""(() => ({
        shown: !document.getElementById('g-browsercard').hidden,
        options: [...document.getElementById('brpick').options].map(o => [o.value, o.textContent]),
        note: !document.getElementById('brnote').hidden}))()""")
    assert got["shown"], got
    assert got["options"] == [["auto", "Automatic"], ["edge", "Microsoft Edge"],
                              ["chrome", "Google Chrome"], ["brave", "Brave"]], got
    assert not got["note"], "a note before anything was picked"
    _pick(tab, "brpick", "chrome")
    said = tab.evaluate("""(() => [!document.getElementById('brnote').hidden,
        document.getElementById('brnote').textContent])()""")
    assert said[0] and "profile of its own" in said[1] and "sign in once more" in said[1], said
    tab.evaluate("async () => { await brSave(); }")
    msg = tab.evaluate("document.getElementById('brmsg').textContent")
    assert "1 account now signs in with Google Chrome" in msg, msg
    assert _browser_of(chase) == "chrome"
    assert not errors, errors
    tab.close()


def test_an_accounts_own_choice_from_its_more_menu(browser, base, chase):
    tab, errors = _page(browser, base)
    tab.wait_for_function("() => (ROWS || []).length > 0")
    tab.evaluate("async () => { await openBrowserDlg(rowFor('Chase Statements', 'primary')); }")
    got = tab.evaluate("""(() => ({
        open: document.getElementById('dlg-browser').open,
        options: [...document.getElementById('bw-pick').options].map(o => o.value),
        picked: document.getElementById('bw-pick').value}))()""")
    assert got["open"], got
    assert got["options"][0] == "same" and got["picked"] == "same", got
    _pick(tab, "bw-pick", "brave")
    assert tab.evaluate("!document.getElementById('bw-note').hidden")
    tab.evaluate("async () => { await bwGo(); }")
    assert _browser_of(chase) == "brave"
    assert "now signs in with Brave" in tab.evaluate("document.getElementById('noticetext').textContent")
    assert not errors, errors
    tab.close()


def test_the_more_menu_names_the_choice(browser, base, chase):
    tab, errors = _page(browser, base)
    tab.wait_for_function("() => (ROWS || []).length > 0")
    tab.evaluate("""() => { const b = document.createElement('button');
        b.dataset.key = keyOf(rowFor('Chase Statements', 'primary'));
        b.setAttribute('aria-expanded', 'false');
        const w = document.createElement('span'); w.className = 'menu-wrap'; w.appendChild(b);
        document.body.appendChild(w); openMenu(b); }""")
    items = tab.evaluate("[...document.querySelectorAll('.menu .mi b')].map(b => b.textContent)")
    assert "Sign-in browser" in items, items
    assert not errors, errors
    tab.close()
