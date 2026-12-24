"""Setting up a password manager for one account's sign-in window (#342).

The action is off until a person opens it from an account's More menu, or
from Settings, Sign-in browser, and then it names the provider and account,
says the risk, and shows its steps only once the box is checked. Each
showing of the dialog starts unchecked, and another account starts unchecked
too. The panel stores nothing about it and sends nothing, and PaperPull
Server does not offer it. The page is read in Playwright's own Chromium with
two made-up rows, and every name is invented.
"""
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
sync_api = pytest.importorskip("playwright.sync_api")

ROW = {"kind": "DOCUMENT", "runnable": True, "needs_setup": False, "documents": 0, "gaps": [], "latest": [],
       "runs": [], "running": None, "settled": False, "last_run": None, "last_outcome": "", "owner": "",
       "group": "investing", "gets": "Statements", "shell": False, "state": "not_started"}


def _open(server, requests):
    html = (app_module.HTML.replace("__FOOTER__", "").replace("__VERSION__", "0.0.0")
            .replace("__SERVER_BAR__", "").replace("__SERVER__", "true" if server else "false"))
    pw = sync_api.sync_playwright().start()
    try:
        chromium = pw.chromium.launch(args=["--disable-extensions", "--no-first-run"])
    except sync_api.Error as e:
        pw.stop()
        pytest.skip("Playwright's own Chromium is not installed here, %s" % str(e).strip().splitlines()[0])
    tab = chromium.new_page()

    def answer(route):
        if route.request.url == "http://panel.test/":
            route.fulfill(status=200, content_type="text/html", body=html)
        else:
            requests.append((route.request.method, route.request.url))
            route.abort()
    tab.route("**/*", answer)
    tab.goto("http://panel.test/")
    tab.evaluate("""(base) => {
        META = {apps: {Chase: {}, Fidelity: {}}, apps_root: 'C:/PaperPull', documents_root: ''};
        ROWS = [Object.assign({}, base, {app: 'Chase', provider: 'Chase', account: 'primary'}),
                Object.assign({}, base, {app: 'Fidelity', provider: 'Fidelity', account: 'second', owner: 'Sam'})];
        loadAccounts = () => Promise.resolve();
    }""", ROW)
    return pw, chromium, tab


@pytest.fixture()
def panel():
    requests = []
    pw, chromium, tab = _open(False, requests)
    tab.requests = requests
    yield tab
    chromium.close()
    pw.stop()


@pytest.fixture()
def server_panel():
    pw, chromium, tab = _open(True, [])
    yield tab
    chromium.close()
    pw.stop()


def _state(tab):
    return tab.evaluate("""(() => ({
        open: document.getElementById('dlg-pm').open,
        title: document.getElementById('pm-title').textContent,
        risk: document.getElementById('pm-risk').textContent,
        checked: document.getElementById('pm-accept').checked,
        steps: !document.getElementById('pm-steps').hidden,
        stepsText: document.getElementById('pm-steps').textContent}))()""")


def _menu(tab, who):
    return tab.evaluate("""(who) => { const r = ROWS[who];
        const b = document.createElement('button');
        b.dataset.key = keyOf(r); b.setAttribute('aria-expanded', 'false');
        const w = document.createElement('span'); w.className = 'menu-wrap'; w.appendChild(b);
        document.body.appendChild(w); openMenu(b);
        return [...document.querySelectorAll('.menu .mi')].map(i => [i.dataset.do, i.querySelector('b').textContent]); }""", who)


def _accept(tab, on=True):
    tab.evaluate("""(on) => { const c = document.getElementById('pm-accept'); c.checked = on;
        c.dispatchEvent(new Event('change', {bubbles: true})); }""", on)


def test_it_is_off_by_default_and_hides_its_steps(panel):
    assert ["password-manager", "Set up a password manager"] in _menu(panel, 0)
    panel.click("[data-do=password-manager]")
    got = _state(panel)
    assert got["open"] and got["title"] == "Set up a password manager for Chase", got
    assert "in the Chase window" in got["risk"] and "other sites" in got["risk"], got
    assert not got["checked"] and not got["steps"], got


def test_accepting_shows_the_steps_and_unchecking_hides_them(panel):
    _menu(panel, 0)
    panel.click("[data-do=password-manager]")
    _accept(panel)
    got = _state(panel)
    assert got["steps"], got
    text = " ".join(got["stepsText"].split())
    for part in ("open the browser's extension store", "official extension", "Lock the manager",
                 "sync off", "remove the extension", "close the window"):
        assert part in text, (part, text)
    _accept(panel, False)
    assert not _state(panel)["steps"]


def test_cancel_closes_it_and_the_next_showing_starts_unchecked(panel):
    _menu(panel, 0)
    panel.click("[data-do=password-manager]")
    _accept(panel)
    panel.click("#dlg-pm button[value=cancel]")
    assert not _state(panel)["open"]
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    got = _state(panel)
    assert got["open"] and not got["checked"] and not got["steps"], got


def test_another_account_starts_unaccepted_and_is_named(panel):
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    assert _state(panel)["steps"]
    panel.evaluate("() => { document.getElementById('dlg-pm').close(); openPasswordManager(ROWS[1]); }")
    got = _state(panel)
    assert got["title"] == "Set up a password manager for Fidelity, Sam", got
    assert "in the Fidelity, Sam window" in got["risk"], got
    assert not got["checked"] and not got["steps"], got


def test_settings_leads_to_the_accounts_own_action(panel):
    panel.evaluate("() => { document.getElementById('g-browsercard').hidden = false; openPmPicker(); }")
    assert panel.evaluate("[...document.getElementById('pmpick').options].map(o => o.textContent)") == \
        ["Chase", "Fidelity, Sam"]
    panel.evaluate("() => { const s = document.getElementById('pmpick'); s.selectedIndex = 1; }")
    panel.evaluate("() => document.querySelector('[data-do=pm-open]').click()")
    got = _state(panel)
    assert got["open"] and "Fidelity, Sam" in got["title"] and not got["steps"], got


def test_it_stores_and_sends_nothing(panel):
    before = panel.evaluate("() => [JSON.stringify(localStorage), JSON.stringify(sessionStorage)]")
    panel.requests.clear()
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    panel.click("#dlg-pm button[value=cancel]")
    panel.evaluate("() => { openPasswordManager(ROWS[1]); }")
    _accept(panel)
    assert panel.evaluate("() => [JSON.stringify(localStorage), JSON.stringify(sessionStorage)]") == before
    assert panel.requests == [], panel.requests


def test_the_panel_has_no_route_that_keeps_it():
    paths = [getattr(r, "path", "") for r in app_module.app.routes]
    assert not [p for p in paths if "password" in p.lower() or "manager" in p.lower()], paths
    for key in ("password", "manager", "vault"):
        assert not [k for k in app_module.__dict__ if k.isupper() and key in k.lower()
                    and k.endswith("_KEY")], key


def test_accounts_are_named_as_the_accounts_list_names_them(panel):
    panel.evaluate("""() => { ROWS.push(Object.assign({}, ROWS[0], {app: 'Amazon', provider: 'Amazon', store: 'amazon.de'}),
        Object.assign({}, ROWS[0], {app: 'Amazon2', provider: 'Amazon', store: 'amazon.com'}));
        document.getElementById('g-browsercard').hidden = false; openPmPicker(); }""")
    names = panel.evaluate("[...document.getElementById('pmpick').options].map(o => o.textContent)")
    assert names == ["Chase", "Fidelity, Sam", "Amazon, amazon.de", "Amazon, amazon.com"], names
    # The Accounts list's own line under the provider starts with the same words.
    assert panel.evaluate("""() => ROWS.slice(1).every(r => subOf(r).startsWith(pmWho(r).slice(r.provider.length + 2)))""")
    panel.evaluate("() => openPasswordManager(ROWS[3])")
    assert _state(panel)["title"].endswith("Amazon, amazon.com")


def test_the_warning_is_always_there_before_the_checkbox_and_hides_nothing(panel):
    for i in (0, 1):
        panel.evaluate("(i) => { document.getElementById('dlg-pm').close?.(); openPasswordManager(ROWS[i]); }", i)
        got = panel.evaluate("""(() => { const w = document.getElementById('pm-shared'), c = document.getElementById('pm-accept');
            return {text: w.textContent.replace(/\\s+/g, ' '), shown: !w.hidden && w.offsetParent !== null,
                    before: Boolean(w.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING)}; })()""")
        assert got["shown"] and got["before"], got
        assert "If two accounts share a sign-in window or browser profile, a password manager installed here " \
            "reaches both" in got["text"], got
        assert "give each account its own window first if you are not sure" in got["text"].lower(), got
        assert "cannot check this here" in got["text"], got
        _accept(panel)
        assert _state(panel)["steps"]
        panel.evaluate("() => document.getElementById('dlg-pm').close()")


def test_a_shared_port_note_from_the_panel_is_shown_and_hides_no_steps(panel):
    panel.evaluate("""() => { ROWS[0].shared_port = {say: 'Fidelity uses the same browser as this account, on port 9300.'};
        openPasswordManager(ROWS[0]); }""")
    assert "port 9300" in panel.evaluate("document.getElementById('pm-shared-say').textContent")
    assert panel.evaluate("!document.getElementById('pm-shared-say').hidden")
    _accept(panel)
    assert _state(panel)["steps"]
    panel.evaluate("() => { document.getElementById('dlg-pm').close(); openPasswordManager(ROWS[1]); }")
    assert panel.evaluate("document.getElementById('pm-shared-say').hidden")


def test_the_account_is_confirmed_before_and_after_signing_in(panel):
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    steps = panel.evaluate("[...document.querySelectorAll('#pm-steps li')].map(li => li.textContent.replace(/\\s+/g, ' ').trim())")
    first, last = steps[0], [x for x in steps if x.startswith("After signing in")]
    assert first.startswith("Make sure you are signing in to the account named above"), first
    assert len(last) == 1, steps
    assert "check that the provider shows the account you meant, such as its name or account number, " \
        "before you run Get new documents" in last[0], last
    assert "does not show that the window is its own" in last[0] and "cannot check" in last[0], last
    assert steps.index(last[0]) > steps.index("Keep the browser's sync off.")
    # Nothing in them says the check proves isolation.
    assert not [x for x in steps if "isolated" in x.lower() or "proves" in x.lower()], steps


def test_no_row_carries_an_isolation_flag(tmp_path, monkeypatch):
    monkeypatch.setenv("APPS_ROOT", str(tmp_path / "apps"))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    d = tmp_path / "apps" / "Chase Statements"
    d.mkdir(parents=True)
    (d / "chase_docs.py").write_text("", encoding="utf-8")
    (d / "storage.py").write_text('SPEC = AppSpec(provider="Chase", kind=DOCUMENT)\n', encoding="utf-8")
    (d / "config.example.json").write_text("{}", encoding="utf-8")
    (d / "config.json").write_text("{}", encoding="utf-8")
    rows = app_module.account_rows()
    assert rows and not [r for r in rows if "pm_own_window" in r]
    assert not hasattr(app_module, "_own_windows")


def test_the_wording_is_a_guide_not_a_lock(panel):
    items = panel.evaluate("""() => { const b = document.createElement('button'); b.dataset.key = keyOf(ROWS[0]);
        b.setAttribute('aria-expanded', 'false'); const w = document.createElement('span'); w.className = 'menu-wrap';
        w.appendChild(b); document.body.appendChild(w); openMenu(b);
        return [...document.querySelectorAll('.menu [data-do=password-manager]')].map(i => i.textContent); }""")
    assert items == ["Set up a password managerSteps and risks for using one here"], items
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    text = " ".join(_state(panel)["stepsText"].split())
    assert "Make sure you are signing in to the account named above, then press Open sign-in window here." in text, text
    assert "Remove the extension from the browser window you installed it in before you change this account's " \
        "sign-in browser. If you already changed it, open that browser's profile for this account to remove it, " \
        "or ask for help." in text, text
    assert "switch back" not in text, text
    assert "Do not run Get new documents until you have checked, after signing in, that the provider shows the " \
        "account you meant." in text, text
    assert "Check that the window shows this account's sign-in and no tabs from another account. If it does " \
        "not, stop here and close it." in text, text
    assert text.index("then press Open sign-in window") < text.index("Check that the window shows")


def test_accounts_that_would_read_alike_get_their_account_in_brackets(panel):
    panel.evaluate("""() => { ROWS.push(Object.assign({}, ROWS[1], {account: 'third'}));
        document.getElementById('g-browsercard').hidden = false; openPmPicker(); }""")
    names = panel.evaluate("[...document.getElementById('pmpick').options].map(o => o.textContent)")
    assert names == ["Chase", "Fidelity, Sam [second]", "Fidelity, Sam [third]"], names
    panel.evaluate("() => openPasswordManager(ROWS[2])")
    assert _state(panel)["title"].endswith("Fidelity, Sam [third]")
    # The Accounts list keeps its own line.
    assert panel.evaluate("() => subOf(ROWS[1]) === subOf(ROWS[2])")


def test_two_installs_of_one_provider_are_told_apart_by_their_folder(panel):
    panel.evaluate("""() => { ROWS = [Object.assign({}, ROWS[0], {app: 'Chase A', account: 'primary'}),
        Object.assign({}, ROWS[0], {app: 'Chase B', account: 'primary'}),
        Object.assign({}, ROWS[0], {app: 'Chase B', account: 'sam'})];
        document.getElementById('g-browsercard').hidden = false; openPmPicker(); }""")
    names = panel.evaluate("[...document.getElementById('pmpick').options].map(o => o.textContent)")
    assert names == ["Chase [primary, Chase A]", "Chase [primary, Chase B]", "Chase, sam"], names
    assert len(set(names)) == 3
    panel.evaluate("() => openPasswordManager(ROWS[1])")
    assert _state(panel)["title"].endswith("Chase [primary, Chase B]")


def test_server_offers_no_action(server_panel):
    items = _menu(server_panel, 0)
    assert not [i for i in items if i[0] == "password-manager"], items
    assert not [i for i in items if "password manager" in i[1].lower()], items
    server_panel.evaluate("() => openPasswordManager(ROWS[0])")
    assert not _state(server_panel)["open"]
    server_panel.evaluate("() => { openPmPicker(); }")
    assert server_panel.evaluate("document.getElementById('pmcard').hidden")


def test_the_dialog_names_no_particular_manager():
    html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
    start = html.index('<dialog id="dlg-pm"')
    dialog = html[start:html.index("</dialog>", start)].lower()
    for name in ("bitwarden", "1password", "lastpass", "keepass", "dashlane", "http"):
        assert name not in dialog, name


def test_the_guide_opens_the_sign_in_window_without_a_watcher(panel):
    panel.evaluate("""() => { window.asked = [];
        startRun = (r, action, opts) => { window.asked.push([keyOf(r), action, Object.keys(opts || {}).sort(), (opts || {}).sink,
                                                            Boolean((opts || {}).then)]); return true; };
        openPasswordManager(ROWS[1]); }""")
    _accept(panel)
    panel.click("#pm-signin")
    # The same call as Get help's button, which sets no `then`, so nothing follows the window.
    # It names its button, which Ubuntu's Chrome check tells the person to press again.
    assert panel.evaluate("window.asked") == [["Fidelity\nsecond", "login", ["onDone", "signinButton", "stay", "watch"],
                                               None, False]]
    assert "Opening the sign-in window" in panel.evaluate("document.getElementById('pm-signsay').textContent")


def test_the_sign_in_button_is_with_the_steps(panel):
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    assert not panel.evaluate("document.getElementById('pm-signin').offsetParent")
    _accept(panel)
    assert panel.evaluate("document.getElementById('pm-signin').offsetParent !== null")


def test_the_sign_in_button_does_nothing_on_server(server_panel):
    server_panel.evaluate("""() => { window.asked = []; startRun = () => { window.asked.push(1); return true; };
        DLG_ROW = ROWS[0]; }""")
    server_panel.evaluate("() => document.querySelector('[data-do=pm-signin]').click()")
    assert server_panel.evaluate("window.asked") == []


def _capture_start(panel):
    panel.evaluate("""() => { window.asked = [];
        startRun = (r, action, opts) => { window.asked.push([keyOf(r), opts]); return true; }; }""")


def test_the_guide_shows_no_launcher_output(panel):
    assert panel.evaluate("document.getElementById('pm-log')") is None
    _capture_start(panel)
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    panel.click("#pm-signin")
    assert panel.evaluate("window.asked[0][1].sink") is None


def test_the_guide_does_not_borrow_the_shared_dialog_row(panel):
    """A Sign-in browser dialog still loading for A must save to A, not to the account the guide shows."""
    panel.evaluate("""() => { window.posted = [];
        getJSON = () => new Promise(res => { window.finish = res; });
        postJSON = (url, body) => { window.posted.push([url, body.account]); return Promise.resolve({browser: 'edge', follows: true, close_first: []}); };
        window.pending = openBrowserDlg(ROWS[0]);
        openPasswordManager(ROWS[1]);
        window.finish({browser: 'edge', choices: [{value: 'edge', name: 'Edge', installed: true}],
                       account: {follows: true, has_config: true, unsettled: false, browser: 'edge'}}); }""")
    panel.evaluate("async () => { await window.pending; await bwGo(); }")
    assert panel.evaluate("window.posted") == [["/api/browser/account", "primary"]]


def test_an_open_that_ends_for_another_showing_is_dropped(panel):
    _capture_start(panel)
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    panel.click("#pm-signin")
    panel.evaluate("() => { document.getElementById('dlg-pm').close(); openPasswordManager(ROWS[1]); }")
    before = panel.evaluate("document.getElementById('pm-signsay').textContent")
    panel.evaluate("() => { RUN.outcome = {opened: true}; RUN.lines = []; window.asked[0][1].onDone(); }")
    assert panel.evaluate("document.getElementById('pm-signsay').textContent") == before == ""
    # The one the guide shows now is told its own.
    _accept(panel)
    panel.click("#pm-signin")
    panel.evaluate("() => { RUN.outcome = {opened: true}; RUN.lines = []; window.asked[1][1].onDone(); }")
    assert panel.evaluate("document.getElementById('pm-signsay').textContent") == "The sign-in window opened."


def test_a_reused_browser_is_warned_of_and_not_called_a_new_window(panel):
    _capture_start(panel)
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    panel.click("#pm-signin")
    panel.evaluate("""() => { RUN.outcome = {opened: true};
        RUN.lines = ['A browser is already listening on port 9300 (/usr/bin/python3 Chrome).',
                     'The sign-in page is open in a new tab there.']; window.asked[0][1].onDone(); }""")
    said = panel.evaluate("document.getElementById('pm-signsay').textContent")
    assert "already open for this sign-in, so the page opened in it" in said and "may belong to another account" in said, said
    assert "The sign-in window opened." not in said and "python" not in said and "/usr" not in said, said


def test_a_reused_browser_where_no_tab_opened_says_so(panel):
    _capture_start(panel)
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    panel.click("#pm-signin")
    panel.evaluate("""() => { RUN.outcome = {opened: true};
        RUN.lines = ['A browser is already listening on port 9300 (Chrome).']; window.asked[0][1].onDone(); }""")
    said = panel.evaluate("document.getElementById('pm-signsay').textContent")
    assert said == ("A browser was already open for this sign-in, and PaperPull could not open the page in it. "
                    "Look in that browser for this account's sign-in page, or close it and try again."), said


def test_a_launch_that_failed_says_so_plainly_and_points_to_nothing_unseen(panel):
    _capture_start(panel)
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    panel.click("#pm-signin")
    panel.evaluate("""() => { RUN.outcome = {opened: false, title: 'No sign-in window opened',
        say: 'PaperPull could not open a browser for Chase. The technical details below say why. Nothing was lost.'};
        RUN.lines = []; window.asked[0][1].onDone(); }""")
    said = panel.evaluate("document.getElementById('pm-signsay').textContent")
    assert said.startswith("The sign-in window did not open."), said
    assert "technical details" not in said and "below" not in said, said
    assert "PaperPull could not open a browser for Chase." in said and "Nothing was lost." in said, said
    # A window that did not open is not called a reused browser either.
    assert "already open" not in said, said


def test_no_script_uses_a_regex_lookbehind():
    """Older Safari and WebKit builds refuse the whole script on one, so none comes back."""
    static = Path(__file__).resolve().parents[1] / "static"
    found = [(p.name, n) for p in sorted(static.glob("*.js"))
             for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
             if "(?<=" in line or "(?<!" in line]
    assert found == [], found


def test_the_launchers_shared_port_warning_is_shown_whatever_the_row_says(panel):
    _capture_start(panel)
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    panel.click("#pm-signin")
    panel.evaluate("""() => { RUN.outcome = {opened: true};
        RUN.lines = ['!! Another config beside this one names port 9300 too.', 'Opened a sign-in browser.'];
        window.asked[0][1].onDone(); }""")
    said = panel.evaluate("document.getElementById('pm-conflict').textContent")
    assert said == ("Another account is set to sign in on the same port, so a password manager installed here would "
                    "reach it too. Give each account that shares this port its own port first (the panel's note on the "
                    "account says how), then open this window again."), said
    assert panel.evaluate("!document.getElementById('pm-conflict').hidden")
    # A known conflict, not a guess, so the steps are not offered, and ticking cannot bring them back.
    assert not _state(panel)["steps"]
    _accept(panel, False)
    _accept(panel)
    assert not _state(panel)["steps"]
    # The next showing starts clean.
    panel.evaluate("() => { document.getElementById('dlg-pm').close(); openPasswordManager(ROWS[1]); }")
    assert panel.evaluate("document.getElementById('pm-conflict').hidden")
    _accept(panel)
    assert _state(panel)["steps"]
    assert ROW.get("shared_port") is None


def test_a_stream_that_ends_before_done_says_contact_was_lost(panel):
    _capture_start(panel)
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    panel.click("#pm-signin")
    panel.evaluate("() => { RUN.code = 'lost'; RUN.outcome = {opened: false, title: 'Lost touch with this run', say: 'x below'}; RUN.lines = []; window.asked[0][1].onDone(); }")
    assert panel.evaluate("document.getElementById('pm-signsay').textContent") == \
        "PaperPull lost contact with the sign-in window. Check whether a window opened before trying again."


def test_labels_still_alike_get_a_position_number(panel):
    got = panel.evaluate("""() => { const base = Object.assign({}, ROWS[0], {provider: 'Fidelity', owner: 'Sam', account: 'joint', app: 'Fidelity'});
        ROWS = [Object.assign({}, base), Object.assign({}, base), Object.assign({}, base, {account: 'solo'})];
        return ROWS.map(pmWho); }""")
    assert got == ["Fidelity, Sam [joint, Fidelity] (1)", "Fidelity, Sam [joint, Fidelity] (2)", "Fidelity, Sam [solo]"], got
    assert len(set(got)) == 3


def test_a_window_that_changes_size_closes_the_more_menu(panel):
    _menu(panel, 0)
    assert panel.evaluate("document.querySelector('.menu') !== null")
    panel.set_viewport_size({"width": 600, "height": 500})
    panel.wait_for_function("() => document.querySelector('.menu') === null")


def test_a_position_number_never_repeats_another_label(panel):
    got = panel.evaluate("""() => { const base = Object.assign({}, ROWS[0], {provider: 'Chase', owner: 'Household', account: 'primary'});
        ROWS = [Object.assign({}, base, {app: 'Chase East'}), Object.assign({}, base, {app: 'Chase East'}),
                Object.assign({}, base, {app: 'Chase West', owner: 'Household [primary, Chase East]'}),
                Object.assign({}, base, {app: 'Chase West', owner: 'Household [primary, Chase East] (1)'})];
        return ROWS.map(pmWho); }""")
    assert len(set(got)) == 4, got


def test_a_resize_that_closes_the_menu_returns_focus_to_its_button(panel):
    panel.evaluate("""() => { const b = document.createElement('button'); b.dataset.do = 'menu'; b.id = 'opener';
        b.dataset.key = keyOf(ROWS[0]); b.setAttribute('aria-expanded', 'false');
        const w = document.createElement('span'); w.className = 'menu-wrap'; w.appendChild(b);
        document.body.appendChild(w); openMenu(b); }""")
    assert panel.evaluate("document.activeElement.closest('.menu') !== null")
    panel.set_viewport_size({"width": 700, "height": 500})
    panel.wait_for_function("() => document.querySelector('.menu') === null")
    assert panel.evaluate("document.activeElement.id") == "opener"


def _launch_with(panel, lines, **outcome):
    panel.click("#pm-signin") if panel.evaluate("document.getElementById('pm-steps').hidden === false") else \
        panel.evaluate("() => document.querySelector('[data-do=pm-signin]').click()")
    panel.evaluate("""([lines, outcome]) => { RUN.outcome = outcome; RUN.lines = lines; RUN.code = outcome.code || '0';
        window.asked[window.asked.length - 1][1].onDone(); }""", [lines, outcome])


def test_a_detected_conflict_is_remembered_for_the_account_until_a_clean_launch(panel):
    _capture_start(panel)
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    _launch_with(panel, ["!! Another config beside this one names port 9300 too."], opened=True)
    panel.evaluate("() => { document.getElementById('dlg-pm').close(); openPasswordManager(ROWS[0]); }")
    assert panel.evaluate("!document.getElementById('pm-conflict').hidden")
    _accept(panel)
    assert not _state(panel)["steps"]
    # Another account is not told of it.
    panel.evaluate("() => { document.getElementById('dlg-pm').close(); openPasswordManager(ROWS[1]); }")
    assert panel.evaluate("document.getElementById('pm-conflict').hidden")
    # A later launch with no such line clears it.
    panel.evaluate("() => { document.getElementById('dlg-pm').close(); PM_CONFLICTS.add(keyOf(ROWS[0])); openPasswordManager(ROWS[0]); "
                   "PM_ROW = ROWS[0]; }")
    panel.evaluate("() => document.querySelector('[data-do=pm-signin]').click()")
    panel.evaluate("""() => { RUN.outcome = {opened: true}; RUN.lines = ['It also means you are NOT signed in here yet. Sign in as you would on']; RUN.code = '0';
        window.asked[window.asked.length - 1][1].onDone(); }""")
    panel.evaluate("() => { document.getElementById('dlg-pm').close(); openPasswordManager(ROWS[0]); }")
    assert panel.evaluate("document.getElementById('pm-conflict').hidden")


def test_a_failed_launch_is_shown_even_when_a_conflict_hides_the_steps(panel):
    _capture_start(panel)
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    panel.click("#pm-signin")
    panel.evaluate("""() => { RUN.code = '5'; RUN.outcome = {opened: false, title: 'No sign-in window opened',
        say: 'PaperPull could not open a browser for Chase. The technical details below say why.'};
        RUN.lines = ['!! Another config beside this one names port 9300 too.']; window.asked[0][1].onDone(); }""")
    got = panel.evaluate("""(() => ({steps: !document.getElementById('pm-steps').hidden,
        said: document.getElementById('pm-signsay').textContent,
        shown: document.getElementById('pm-signsay').offsetParent !== null,
        conflict: !document.getElementById('pm-conflict').hidden}))()""")
    assert not got["steps"] and got["conflict"] and got["shown"], got
    assert got["said"].startswith("The sign-in window did not open.") and "could not open a browser" in got["said"], got


def test_three_accounts_on_one_port_each_get_the_warning_and_no_steps(panel):
    _capture_start(panel)
    panel.evaluate("""() => { ROWS.push(Object.assign({}, ROWS[1], {account: 'third', owner: 'Pat'}));
        window.said = []; }""")
    for i in range(3):
        panel.evaluate("(i) => { const d = document.getElementById('dlg-pm'); if (d.open) d.close(); openPasswordManager(ROWS[i]); }", i)
        _accept(panel)
        panel.click("#pm-signin")
        panel.evaluate("""(i) => { RUN.code = '0'; RUN.outcome = {opened: true};
            RUN.lines = ['!! 2 other configs beside this one name port 9300 too.']; window.asked[i][1].onDone(); }""", i)
    for i in range(3):
        panel.evaluate("(i) => { const d = document.getElementById('dlg-pm'); if (d.open) d.close(); openPasswordManager(ROWS[i]); }", i)
        _accept(panel)
        got = panel.evaluate("""(() => ({text: document.getElementById('pm-conflict').textContent,
            shown: !document.getElementById('pm-conflict').hidden, steps: !document.getElementById('pm-steps').hidden}))()""")
        assert got["shown"] and not got["steps"], (i, got)
        assert "Give each account that shares this port its own port first" in got["text"], got


def test_labels_that_differ_only_in_spacing_are_told_apart(panel):
    got = panel.evaluate("""() => { const base = Object.assign({}, ROWS[0], {provider: 'Fidelity', account: 'primary', app: 'Fidelity'});
        ROWS = [Object.assign({}, base, {owner: 'Household Account'}), Object.assign({}, base, {owner: 'Household  Account'}),
                Object.assign({}, base, {owner: 'Household\u00a0Account '}), Object.assign({}, base, {owner: 'House\u200bhold Account'})];
        document.getElementById('g-browsercard').hidden = false; openPmPicker();
        return [...document.getElementById('pmpick').options].map(o => o.text); }""")
    read = [" ".join(re.sub("[\u200b-\u200d\u2060\ufeff]", "", g).split()) for g in got]
    assert len(set(read)) == 4, got
    assert all(g.startswith("Fidelity, Household Account") for g in read), got


def test_a_number_stays_with_its_account_when_the_list_is_read_in_another_order(panel):
    got = panel.evaluate("""() => { const base = Object.assign({}, ROWS[0], {provider: 'Chase', account: 'primary', owner: 'Dana'});
        const one = Object.assign({}, base, {app: 'Chase Statements'}), two = Object.assign({}, base, {app: 'Chase  Statements'});
        const said = rows => { ROWS = rows; return [pmWho(one), pmWho(two)]; };
        return [said([one, two]), said([two, one])]; }""")
    assert got[0] == got[1], got
    assert {g[-3:] for g in got[0]} == {"(1)", "(2)"}, got


def test_a_name_is_shown_as_it_was_written(panel):
    name = "Dana \U0001F469\u200d\U0001F467"
    got = panel.evaluate("""(name) => { ROWS = [Object.assign({}, ROWS[0], {owner: name})]; return pmWho(ROWS[0]); }""", name)
    assert name in got, got
