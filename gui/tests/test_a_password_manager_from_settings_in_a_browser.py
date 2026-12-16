"""The password manager guide from Settings and from the More menu, in the real panel (#342).

The real panel is served on 127.0.0.1 and read in Playwright's own Chromium,
with made-up installs under tmp_path. Settings is reached by its own address
and the More menu by pressing its button, as a person does.
"""
import json
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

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


FAKE_STREAM = """() => {
    window.opened = [];
    window.EventSource = class {
        constructor(url) { this.url = url; this.on = {}; window.opened.push(this); }
        addEventListener(n, f) { this.on[n] = f; }
        close() {}
        fire(n, data) { this.on[n]({data}); }
    };
}"""
SHARED = "!! Another config beside this one names port 9471 too."
LAUNCHED = "It also means you are NOT signed in here yet. Sign in as you would on"


def _finish(tab, lines, code="0"):
    """End the newest launch as the server would, and wait for the account refresh it causes to be
    answered and drawn, not just asked for."""
    tab.evaluate("() => { window.before = ROWS; }")
    with tab.expect_response(lambda r: "/api/accounts" in r.url and r.request.method == "GET"):
        tab.evaluate("""([lines, code]) => { const es = opened[opened.length - 1];
            for (const l of lines) es.onmessage({data: l}); es.fire('done', code); }""", [lines, code])
    tab.wait_for_function("() => ROWS !== window.before && RUN.state === 'done'")


def _open_guide(tab, key):
    tab.evaluate("(key) => { const d = document.getElementById('dlg-pm'); if (d.open) d.close(); openPasswordManager(rowByKey(key)); }", key)


def _guide_state(tab):
    return tab.evaluate("""(() => ({conflict: !document.getElementById('pm-conflict').hidden,
        recheck: !document.getElementById('pm-recheck').hidden,
        steps: !document.getElementById('pm-steps').hidden}))()""")


def test_a_conflict_survives_the_account_refresh_that_ends_a_launch(browser, base, lookalikes):
    """The normal sequence: press the button, let the launch finish (which reads the accounts again),
    then close and reopen the guide."""
    tab, errors = _page(browser, base)
    tab.evaluate(FAKE_STREAM)
    key = tab.evaluate("keyOf(ROWS[0])")
    _open_guide(tab, key)
    tab.check("#pm-accept")
    tab.click("#pm-signin")
    _finish(tab, [SHARED, "Opened a sign-in browser."])
    _open_guide(tab, key)
    tab.check("#pm-accept")
    assert _guide_state(tab) == {"conflict": True, "recheck": True, "steps": False}
    assert not errors, errors
    tab.close()


def test_the_visible_button_checks_again_and_a_clean_launch_clears_the_conflict(browser, base, lookalikes):
    tab, errors = _page(browser, base)
    tab.evaluate(FAKE_STREAM)
    key = tab.evaluate("keyOf(ROWS[0])")
    _open_guide(tab, key)
    tab.check("#pm-accept")
    tab.click("#pm-signin")
    _finish(tab, [SHARED])
    _open_guide(tab, key)
    tab.check("#pm-accept")
    assert _guide_state(tab) == {"conflict": True, "recheck": True, "steps": False}
    # Still shared: pressing the visible button again keeps it.
    tab.click("#pm-signin2")
    assert tab.evaluate("opened.length") == 2 and tab.evaluate("opened[1].url").endswith("action=login")
    _finish(tab, [SHARED])
    assert _guide_state(tab)["conflict"] is True
    # Ports given back their own: a clean launch clears it and the steps show once the box is ticked.
    tab.click("#pm-signin2")
    _finish(tab, [LAUNCHED])
    assert _guide_state(tab) == {"conflict": False, "recheck": False, "steps": True}
    assert not errors, errors
    tab.close()


def test_a_clean_sign_in_from_elsewhere_clears_the_conflict_too(browser, base, lookalikes):
    tab, errors = _page(browser, base)
    tab.evaluate(FAKE_STREAM)
    key = tab.evaluate("keyOf(ROWS[0])")
    _open_guide(tab, key)
    tab.check("#pm-accept")
    tab.click("#pm-signin")
    _finish(tab, [SHARED])
    tab.evaluate("() => document.getElementById('dlg-pm').close()")
    # A sign-in pressed on the account's page, not from the guide, finishing clean.
    tab.evaluate("(key) => { startRun(rowByKey(key), 'login', {stay: true}); }", key)
    _finish(tab, [LAUNCHED])
    _open_guide(tab, key)
    tab.check("#pm-accept")
    assert _guide_state(tab) == {"conflict": False, "recheck": False, "steps": True}
    # Another kind of run says nothing about the port and changes nothing.
    tab.evaluate("(key) => { PM_CONFLICTS.add(key); startRun(rowByKey(key), 'verify', {stay: true}); }", key)
    _finish(tab, [])
    assert tab.evaluate("(key) => PM_CONFLICTS.has(key)", key) is True
    assert not errors, errors
    tab.close()


def _conflicted(tab, key):
    tab.evaluate(FAKE_STREAM)
    _open_guide(tab, key)
    tab.check("#pm-accept")
    tab.click("#pm-signin")
    _finish(tab, [SHARED])
    _open_guide(tab, key)
    tab.check("#pm-accept")
    assert _guide_state(tab) == {"conflict": True, "recheck": True, "steps": False}


@pytest.mark.parametrize("what, lines, code", [
    ("a refused sign-in, the account running in another tab", ["Another run of this account is going."], "1"),
    ("a cancelled one", ["Stopped."], "130"),
    ("a stop from the person", [], "stopped"),
    ("a lost stream", [], "lost"),
    ("a launch that printed its note but failed", [LAUNCHED], "5"),
])
def test_a_refused_or_cancelled_recheck_keeps_the_conflict(browser, base, lookalikes, what, lines, code):
    tab, errors = _page(browser, base)
    key = tab.evaluate("keyOf(ROWS[0])")
    _conflicted(tab, key)
    tab.click("#pm-signin2")
    _finish(tab, lines, code)
    _open_guide(tab, key)
    tab.check("#pm-accept")
    assert _guide_state(tab) == {"conflict": True, "recheck": True, "steps": False}, what
    assert not errors, errors
    tab.close()


def test_a_clean_recheck_with_the_dialog_open_leaves_no_stale_port_note(browser, base, lookalikes):
    # Two accounts really do name one port, so the panel's own note is there when the guide opens.
    second = lookalikes / "config.second.json"
    cfg = json.loads(second.read_text(encoding="utf-8"))
    cfg["cdp_url"] = "http://127.0.0.1:9471"
    second.write_text(json.dumps(cfg), encoding="utf-8")
    tab, errors = _page(browser, base)
    tab.evaluate(FAKE_STREAM)
    key = tab.evaluate("keyOf(ROWS.find(r => r.account === 'primary'))")
    _open_guide(tab, key)
    assert tab.evaluate("!document.getElementById('pm-shared-say').hidden")
    tab.check("#pm-accept")
    tab.click("#pm-signin")
    _finish(tab, [SHARED])
    assert tab.evaluate("document.getElementById('pm-steps').hidden")
    # The port is fixed, then the check is made again from the visible button, the dialog never closed.
    cfg["cdp_url"] = "http://127.0.0.1:9472"
    second.write_text(json.dumps(cfg), encoding="utf-8")
    tab.click("#pm-signin2")
    _finish(tab, [LAUNCHED])
    assert _guide_state(tab) == {"conflict": False, "recheck": False, "steps": True}
    assert tab.evaluate("document.getElementById('pm-shared-say').hidden")
    assert tab.evaluate("document.getElementById('pm-shared-say').textContent") == ""
    assert not errors, errors
    tab.close()


def test_a_conflict_in_the_freshly_read_rows_shows_its_note_after_a_clean_launch(browser, base, lookalikes):
    """The note read before the launch goes. A note the refreshed rows carry shows, even when its words are the same."""
    second = lookalikes / "config.second.json"
    cfg = json.loads(second.read_text(encoding="utf-8"))
    cfg["cdp_url"] = "http://127.0.0.1:9471"
    second.write_text(json.dumps(cfg), encoding="utf-8")
    tab, errors = _page(browser, base)
    tab.evaluate(FAKE_STREAM)
    key = tab.evaluate("keyOf(ROWS.find(r => r.account === 'primary'))")
    _open_guide(tab, key)
    before = tab.evaluate("document.getElementById('pm-shared-say').textContent")
    assert before
    tab.check("#pm-accept")
    tab.click("#pm-signin")
    # The launch is clean, but the port is still shared when the accounts are read again.
    _finish(tab, [LAUNCHED])
    assert tab.evaluate("!document.getElementById('pm-shared-say').hidden")
    assert tab.evaluate("document.getElementById('pm-shared-say').textContent") == before
    assert not errors, errors
    tab.close()
