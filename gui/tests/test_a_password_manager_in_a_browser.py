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
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
sync_api = pytest.importorskip("playwright.sync_api")

ROW = {"kind": "DOCUMENT", "runnable": True, "needs_setup": False, "documents": 0, "gaps": [], "latest": [],
       "runs": [], "running": None, "settled": False, "last_run": None, "last_outcome": "", "owner": "",
       "group": "investing", "gets": "Statements", "shell": False, "state": "not_started",
       "pm_own_window": True}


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


def test_a_shared_sign_in_window_gets_a_warning_and_no_steps(panel):
    panel.evaluate("""() => { ROWS[0].shared_port = {say: 'Fidelity uses the same browser as this account, on port 9300. Change cdp_url.'};
        ROWS[0].pm_own_window = false;
        openPasswordManager(ROWS[0]); }""")
    got = panel.evaluate("""(() => ({
        shared: !document.getElementById('pm-shared').hidden,
        text: document.getElementById('pm-shared').textContent,
        consent: !document.getElementById('pm-consent').hidden,
        steps: !document.getElementById('pm-steps').hidden}))()""")
    assert got["shared"] and not got["consent"] and not got["steps"], got
    assert "may share its sign-in window or browser profile" in got["text"] and "own window and profile first" in got["text"], got
    assert "port 9300" in got["text"], got
    # The check cannot reveal them either.
    _accept(panel)
    assert not _state(panel)["steps"]
    # An account that shares nothing is offered the steps again.
    panel.evaluate("() => { document.getElementById('dlg-pm').close(); openPasswordManager(ROWS[1]); }")
    _accept(panel)
    assert _state(panel)["steps"]


def test_the_wording_is_a_guide_not_a_lock(panel):
    items = panel.evaluate("""() => { const b = document.createElement('button'); b.dataset.key = keyOf(ROWS[0]);
        b.setAttribute('aria-expanded', 'false'); const w = document.createElement('span'); w.className = 'menu-wrap';
        w.appendChild(b); document.body.appendChild(w); openMenu(b);
        return [...document.querySelectorAll('.menu [data-do=password-manager]')].map(i => i.textContent); }""")
    assert items == ["Set up a password managerSteps and risks for using one here"], items
    panel.evaluate("() => openPasswordManager(ROWS[0])")
    _accept(panel)
    text = " ".join(_state(panel)["stepsText"].split())
    assert "Close this guide, go to this account and press Open sign-in window." in text, text
    assert "the extension stays in the old browser's window" in text, text
    assert "If Get new documents starts on its own, let it finish. If the window closes, open it again from " \
        "this account to carry on." in text, text
    assert "Check that the window shows this account's sign-in and no tabs from another account. If it does " \
        "not, stop here and close it." in text, text
    assert text.index("press Open sign-in window") < text.index("Check that the window shows")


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


def test_an_account_the_server_cannot_vouch_for_gets_the_warning(panel):
    panel.evaluate("() => { ROWS[1].pm_own_window = false; openPasswordManager(ROWS[1]); }")
    _accept(panel)
    got = _state(panel)
    assert not got["steps"] and panel.evaluate("!document.getElementById('pm-shared').hidden")


# -- what the server says of each account's window --------------------------------

def _install(root, folder, accounts, provider="Chase", example=None):
    d = root / folder
    d.mkdir(parents=True)
    (d / "chase_docs.py").write_text("", encoding="utf-8")
    (d / "storage.py").write_text('SPEC = AppSpec(provider="%s", kind=DOCUMENT)\n' % provider, encoding="utf-8")
    (d / "config.example.json").write_text(json.dumps({"cdp_url": example} if example else {}),
                                           encoding="utf-8")
    for name, cfg in accounts.items():
        (d / ("config.json" if name == "primary" else "config.%s.json" % name)).write_text(
            json.dumps(cfg), encoding="utf-8")
    return d


@pytest.fixture()
def apps_root(tmp_path, monkeypatch):
    monkeypatch.setenv("APPS_ROOT", str(tmp_path / "apps"))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    return tmp_path / "apps"


def _own(root):
    return {(r["app"], r["account"]): r["pm_own_window"] for r in app_module.account_rows()}


def test_an_account_with_its_own_port_and_profile_has_its_own_window(apps_root, tmp_path):
    _install(apps_root, "One", {"primary": {"cdp_url": "http://127.0.0.1:9601", "profile_dir": str(tmp_path / "p1")}})
    _install(apps_root, "Two", {"primary": {"cdp_url": "http://127.0.0.1:9602", "profile_dir": str(tmp_path / "p2")}})
    assert _own(apps_root) == {("One", "primary"): True, ("Two", "primary"): True}


def test_two_accounts_on_one_profile_with_different_ports_do_not(apps_root, tmp_path):
    shared = str(tmp_path / "same")
    _install(apps_root, "One", {"primary": {"cdp_url": "http://127.0.0.1:9601", "profile_dir": shared},
                                "sam": {"cdp_url": "http://127.0.0.1:9602", "profile_dir": shared + "/../same"}})
    _install(apps_root, "Two", {"primary": {"cdp_url": "http://127.0.0.1:9603", "profile_dir": str(tmp_path / "p")}})
    got = _own(apps_root)
    assert got[("One", "primary")] is False and got[("One", "sam")] is False, got
    assert got[("Two", "primary")] is True, got


def test_two_accounts_on_one_port_do_not(apps_root, tmp_path):
    _install(apps_root, "One", {"primary": {"cdp_url": "http://127.0.0.1:9601", "profile_dir": str(tmp_path / "a")}})
    _install(apps_root, "Two", {"primary": {"cdp_url": "http://127.0.0.1:9601", "profile_dir": str(tmp_path / "b")}})
    assert set(_own(apps_root).values()) == {False}


def test_an_account_with_no_cdp_url_is_not_vouched_for(apps_root, tmp_path):
    _install(apps_root, "One", {"primary": {"profile_dir": str(tmp_path / "a")}})
    assert _own(apps_root) == {("One", "primary"): False}


def test_a_profile_left_out_is_the_installs_shared_one(apps_root):
    _install(apps_root, "One", {"primary": {"cdp_url": "http://127.0.0.1:9601"},
                                "sam": {"cdp_url": "http://127.0.0.1:9602"}})
    assert set(_own(apps_root).values()) == {False}


def test_one_account_without_its_own_port_leaves_every_account_of_that_provider_unvouched(apps_root, tmp_path):
    """Chase's default port is another account's to take, so none of its accounts is told its own."""
    _install(apps_root, "One", {"primary": {"cdp_url": "http://127.0.0.1:9601", "profile_dir": str(tmp_path / "a")},
                                "sam": {"profile_dir": str(tmp_path / "b")}})
    _install(apps_root, "Two", {"primary": {"cdp_url": "http://127.0.0.1:9602", "profile_dir": str(tmp_path / "c")}})
    got = _own(apps_root)
    assert got[("One", "primary")] is False and got[("One", "sam")] is False, got
    # Another install of the same provider is Chase too.
    assert got[("Two", "primary")] is False, got


def test_one_account_without_its_own_profile_leaves_every_account_of_that_provider_unvouched(apps_root, tmp_path):
    """BofA's default profile is the install's own, and no one can say who else opens it."""
    _install(apps_root, "One", {"primary": {"cdp_url": "http://127.0.0.1:9601", "profile_dir": str(tmp_path / "a")},
                                "sam": {"cdp_url": "http://127.0.0.1:9602"}})
    got = _own(apps_root)
    assert got == {("One", "primary"): False, ("One", "sam"): False}, got


def test_an_implicit_default_port_counts_against_another_providers_explicit_one(apps_root, tmp_path):
    """E-ZPass names 9284 outright and Interactive Brokers comes with it."""
    _install(apps_root, "EZPass", {"primary": {"cdp_url": "http://127.0.0.1:9283", "profile_dir": str(tmp_path / "a")},
                                   "sam": {"cdp_url": "http://127.0.0.1:9284", "profile_dir": str(tmp_path / "b")}},
             provider="E-ZPass", example="http://127.0.0.1:9283")
    _install(apps_root, "IBKR", {"primary": {"profile_dir": str(tmp_path / "c")}},
             provider="Interactive Brokers", example="http://127.0.0.1:9284")
    got = _own(apps_root)
    assert got[("EZPass", "sam")] is False and got[("IBKR", "primary")] is False, got
    assert got[("EZPass", "primary")] is True, got


def test_a_default_port_nobody_else_holds_is_its_own(apps_root, tmp_path):
    _install(apps_root, "IBKR", {"primary": {"profile_dir": str(tmp_path / "c")}},
             provider="Interactive Brokers", example="http://127.0.0.1:9284")
    _install(apps_root, "EZPass", {"primary": {"cdp_url": "http://127.0.0.1:9283", "profile_dir": str(tmp_path / "a")}},
             provider="E-ZPass", example="http://127.0.0.1:9283")
    assert set(_own(apps_root).values()) == {True}


@pytest.mark.skipif(not hasattr(__import__("os"), "symlink"), reason="no links here")
def test_a_brand_folder_that_is_a_link_to_another_accounts_profile_does_not_pass(apps_root, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    b.mkdir()
    try:
        (tmp_path / "a-googlechrome").symlink_to(b, target_is_directory=True)
    except OSError:
        pytest.skip("links cannot be made here")
    _install(apps_root, "One", {"primary": {"cdp_url": "http://127.0.0.1:9601", "profile_dir": str(a)},
                                "sam": {"cdp_url": "http://127.0.0.1:9602", "profile_dir": str(b)}})
    assert set(_own(apps_root).values()) == {False}
