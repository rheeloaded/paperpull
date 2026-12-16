"""The password manager guide from Settings and from the More menu, in the real panel (#342).

The real panel is served on 127.0.0.1 and read in Playwright's own Chromium,
with made-up installs under tmp_path. Settings is reached by its own address
and the More menu by pressing its button, as a person does.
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
def lookalikes(tmp_path, monkeypatch):
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "settings"))
    monkeypatch.setattr(app_module, "_settings_path", lambda: tmp_path / "settings" / "settings.json")
    app_module._write_settings({"terms_accepted": app_module.TERMS_VERSION})
    monkeypatch.setenv("APPS_ROOT", str(tmp_path / "apps"))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    from paperpull_core import browser as core_browser
    monkeypatch.setattr(core_browser, "installed_brands", lambda: ["edge", "chrome"])
    monkeypatch.setattr(core_browser, "debug_port_holder", lambda port, timeout=1.5: None)
    d = tmp_path / "apps" / "Chase Statements"
    d.mkdir(parents=True)
    (d / "chase_docs.py").write_text("", encoding="utf-8")
    (d / "storage.py").write_text('SPEC = AppSpec(provider="Chase", kind=DOCUMENT)\n', encoding="utf-8")
    (d / "config.example.json").write_text("{}", encoding="utf-8")
    for name, port in (("config.json", 9471), ("config.second.json", 9472)):
        (d / name).write_text(json.dumps({"output_dir": str(tmp_path / "out"), "owner": "Sam",
                                          "cdp_url": "http://127.0.0.1:%d" % port}), encoding="utf-8")
    return d


def _page(browser, base, size=None):
    tab = browser.new_page(viewport=size) if size else browser.new_page()
    errors = []
    tab.on("pageerror", lambda e: errors.append(str(e)))
    tab.goto(base + "/")
    tab.wait_for_function("() => typeof META !== 'undefined' && META && (ROWS || []).length > 1")
    return tab, errors


def _options(tab):
    return tab.evaluate("[...document.getElementById('pmpick').options].map(o => [o.value, o.textContent])")


def test_settings_offers_each_lookalike_account_and_opens_the_one_chosen(browser, base, lookalikes):
    tab, errors = _page(browser, base)
    tab.evaluate("() => { location.hash = '#/settings'; }")
    tab.wait_for_selector("#pmpick", state="visible")
    names = [t for _v, t in _options(tab)]
    assert names == ["Chase, Sam [primary]", "Chase, Sam [second]"] or sorted(names) == \
        ["Chase, Sam [primary]", "Chase, Sam [second]"], names
    tab.evaluate("""() => { window.asked = [];
        startRun = (r, action, opts) => { window.asked.push([r.account, action, Boolean((opts || {}).then)]); return true; }; }""")
    second = [v for v, t in _options(tab) if t.endswith("[second]")][0]
    tab.select_option("#pmpick", second)
    tab.click("[data-do=pm-open]")
    assert tab.evaluate("document.getElementById('pm-title').textContent") == \
        "Set up a password manager for Chase, Sam [second]"
    tab.evaluate("() => { const c = document.getElementById('pm-accept'); c.checked = true; "
                 "c.dispatchEvent(new Event('change', {bubbles: true})); }")
    tab.click("#pm-signin")
    assert tab.evaluate("window.asked") == [["second", "login", False]]
    assert not errors, errors
    tab.close()


def test_settings_keeps_the_choice_on_re_entry_and_disables_with_no_accounts(browser, base, lookalikes):
    tab, errors = _page(browser, base)
    tab.evaluate("() => { location.hash = '#/settings'; }")
    tab.wait_for_selector("#pmpick", state="visible")
    second = [v for v, t in _options(tab) if t.endswith("[second]")][0]
    tab.select_option("#pmpick", second)
    tab.evaluate("() => { location.hash = '#/'; }")
    tab.wait_for_function("() => VIEW === 'home'")
    tab.evaluate("() => { location.hash = '#/settings'; }")
    tab.wait_for_function("() => VIEW === 'settings'")
    assert tab.evaluate("document.getElementById('pmpick').value") == second
    assert tab.evaluate("document.querySelector('[data-do=pm-open]').disabled") is False
    tab.evaluate("() => { ROWS = []; renderSettings(); }")
    assert tab.evaluate("document.querySelector('[data-do=pm-open]').disabled") is True
    assert not errors, errors
    tab.close()


def test_the_more_menu_stays_reachable_in_a_small_window(browser, base, lookalikes):
    tab, errors = _page(browser, base, {"width": 640, "height": 520})
    tab.evaluate("() => { location.hash = '#/'; }")
    tab.wait_for_selector("[data-do=menu]", state="visible")
    tab.evaluate("() => document.querySelector('[data-do=menu]').click()")
    tab.wait_for_selector(".menu .mi")
    got = tab.evaluate("""(() => {
        const m = document.querySelector('.menu'), first = [...m.querySelectorAll('.mi b')].find(b => b.textContent === 'Restore deleted files');
        first.scrollIntoView({block: 'nearest'});
        const f = first.getBoundingClientRect(), r = m.getBoundingClientRect();
        return {top: f.top, bottom: f.bottom, vh: innerHeight, menuTop: r.top, menuBottom: r.bottom,
                scrolls: getComputedStyle(m).overflowY}; })()""")
    assert got["top"] >= 0 and got["bottom"] <= got["vh"], got
    assert got["menuTop"] >= 0 and got["menuBottom"] <= got["vh"] + 1, got
    assert got["scrolls"] == "auto", got
    assert not errors, errors
    tab.close()


def test_a_short_desktop_menu_never_goes_past_the_viewport(browser, base, lookalikes):
    tab, errors = _page(browser, base, {"width": 1000, "height": 220})
    got = tab.evaluate("""(() => {
        const b = document.createElement('button'); b.dataset.key = keyOf(ROWS[0]); b.setAttribute('aria-expanded', 'false');
        const w = document.createElement('span'); w.className = 'menu-wrap';
        w.style.cssText = 'position: fixed; top: 90px; left: 400px;'; b.style.cssText = 'height: 40px; width: 40px';
        w.appendChild(b); document.body.appendChild(w); openMenu(b);
        const m = document.querySelector('.menu'), r = m.getBoundingClientRect();
        return {top: r.top, bottom: r.bottom, vh: innerHeight, fixed: getComputedStyle(m).position === 'fixed',
                scrolls: m.scrollHeight > m.clientHeight}; })()""")
    assert not got["fixed"], got
    assert got["top"] >= 0 and got["bottom"] <= got["vh"], got
    assert got["scrolls"], got
    assert not errors, errors
    tab.close()


def test_a_conflict_survives_the_account_refresh_that_ends_a_launch(browser, base, lookalikes):
    """The normal sequence: press the button, let the launch finish (which reads the accounts again),
    then close and reopen the guide."""
    tab, errors = _page(browser, base)
    tab.evaluate("""() => {
        window.opened = [];
        window.EventSource = class {
            constructor(url) { this.url = url; this.on = {}; window.opened.push(this); }
            addEventListener(n, f) { this.on[n] = f; }
            close() {}
            fire(n, data) { this.on[n]({data}); }
        };
        window.reads = 0;
        const real = loadAccounts;
        loadAccounts = async () => { window.reads += 1; return real(); };
        window.first = keyOf(ROWS[0]);
        openPasswordManager(ROWS[0]);
        const c = document.getElementById('pm-accept'); c.checked = true; c.dispatchEvent(new Event('change', {bubbles: true}));
    }""")
    tab.click("#pm-signin")
    tab.evaluate("""() => { const es = opened[0];
        es.onmessage({data: '!! Another config beside this one names port 9471 too.'});
        es.onmessage({data: 'Opened a sign-in browser.'});
        es.fire('done', '0'); }""")
    tab.wait_for_function("() => window.reads > 0")
    tab.wait_for_function("() => (ROWS || []).length > 1 && RUN.state === 'done'")
    tab.evaluate("() => { document.getElementById('dlg-pm').close(); openPasswordManager(rowByKey(window.first)); }")
    got = tab.evaluate("""(() => { const c = document.getElementById('pm-accept'); c.checked = true;
        c.dispatchEvent(new Event('change', {bubbles: true}));
        return {conflict: !document.getElementById('pm-conflict').hidden, steps: !document.getElementById('pm-steps').hidden}; })()""")
    assert got == {"conflict": True, "steps": False}, got
    assert not errors, errors
    tab.close()
