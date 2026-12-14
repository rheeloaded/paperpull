"""The plain Get new on the accounts list asks for the dates the person chose.

Somebody set Amazon to One year, 2026, and pressed Get new from the accounts
list. The run read every year back to 2015, because only the button on the
account's own page read the dates, and every other Get new started with none.
These run the page's own script, in Playwright's own headless Chromium,
against the real panel on a free local port. Each app prints and stops, every
setting is under a temp folder, and no browser of the person's is started.
"""
import json
import socket
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
uvicorn = pytest.importorskip("uvicorn")
sync_api = pytest.importorskip("playwright.sync_api")

APP = '''
import json, os, sys, time
from pathlib import Path
here = Path(__file__).resolve().parent
print("[1/2] Saving a document", flush=True)
for _ in range(1200):
    if (here / "go").exists():
        break
    time.sleep(0.05)
counts = {"manual_review": 1 if (here / "aside").exists() else 0, "failed": 0,
          "validation_failures": 0, "new_files": 4, "stopped": 0}
print("PAPERPULL_RUN_RESULT " + os.environ.get("PAPERPULL_RUN_MARK", "") + " " + json.dumps(counts), flush=True)
'''


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch()
        except sync_api.Error:
            # Never the error's own words, which hold the path Chromium was looked for at.
            pytest.skip("Playwright's own Chromium is not installed here")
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
def apps(tmp_path, monkeypatch):
    """An apps root of its own holding two apps nothing has run yet."""
    for name in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "settings"))
    # On a Mac the settings are under the home folder, which no variable above
    # moves, so the file itself is named (conftest holds the home folder too).
    monkeypatch.setattr(app_module, "_settings_path", lambda: tmp_path / "settings" / "settings.json")
    app_module._write_settings({"terms_accepted": app_module.TERMS_VERSION})
    monkeypatch.setenv("APPS_ROOT", str(tmp_path / "apps"))
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    app_module._RUNS.clear()
    folders = []
    for name in ("Shop Docs", "Store Docs"):
        folder = tmp_path / "apps" / name
        folder.mkdir(parents=True)
        (folder / (name.lower().replace(" ", "_") + ".py")).write_text(APP, encoding="utf-8")
        app_module._account_root({"dir": str(folder)}, "primary").mkdir(parents=True, exist_ok=True)
        folders.append(folder)
    return folders




@pytest.fixture()
def tab(browser, base, apps):
    context = browser.new_context()
    page = context.new_page()
    # Every address a run is asked for, which is what the server would get.
    page.add_init_script("""
      window.__runs = [];
      const Real = window.EventSource;
      window.EventSource = function (url) {
        if (String(url).startsWith('/api/run?')) window.__runs.push(String(url));
        return new Real(url);
      };
      window.EventSource.prototype = Real.prototype;
      localStorage.setItem('scope', JSON.stringify({by: 'year', year: '2026', start: '', end: ''}));
    """)
    page.goto(base + "/#/")
    yield page
    context.close()


def release(folder):
    (folder / "go").write_text("", encoding="utf-8")


def asked(tab):
    tab.wait_for_function("window.__runs.length > 0", timeout=60000)
    return tab.evaluate("window.__runs[0]")


def test_get_new_on_the_accounts_list_asks_for_the_year_chosen(tab, apps):
    # An account that was checked and has nothing new offers Get new on the list.
    tab.wait_for_selector("#h-body .acct")
    tab.evaluate("""ROWS[0].state = 'current'; ROWS[0].checked_quiet = new Date().toISOString();
                    ROWS[0].runnable = true; renderAll()""")
    tab.wait_for_selector("#view-home [data-do=run][data-action=all]")
    tab.click("#view-home [data-do=run][data-action=all]")
    q = asked(tab)
    assert "action=all" in q and "year=2026" in q, q
    release(apps[0])


def test_get_new_on_the_account_page_still_asks_for_the_year_chosen(tab, apps):
    tab.goto(tab.url.split("#")[0] + "#/a/Shop%20Docs/primary")
    tab.wait_for_selector("#view-account [data-do=run][data-action=all]")
    tab.click("#view-account [data-do=run][data-action=all]")
    assert "year=2026" in asked(tab)
    release(apps[0])


def test_a_chosen_range_is_kept_too_and_every_year_asks_for_none(tab, apps):
    tab.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'range', start: '2026-01-01', end: '2026-06-30'}))")
    assert tab.evaluate("scopeFromSaved()") == {"year": "", "start": "2026-01-01", "end": "2026-06-30"}
    tab.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'all'}))")
    assert tab.evaluate("scopeFromSaved()") == {"year": "", "start": "", "end": ""}


def row_is(tab, **fields):
    tab.wait_for_selector("#h-body .acct")
    tab.evaluate("""f => { Object.assign(ROWS[0], {runnable: true, needs_setup: false, shell: false}, f);
                         renderAll(); }""", fields)


def press(tab, selector):
    tab.wait_for_selector(selector)
    tab.click(selector)
    return asked(tab)


def test_a_stopped_list_still_asks_for_the_chosen_dates_and_says_what_is_left(tab, apps):
    """Chase stopped listing 2025. This Get new reads 2026, and the row says the rest is not read."""
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "action=all" in q and "year=2026" in q, q
    release(apps[0])


def test_continue_keeps_every_year_not_the_chosen_one(tab, apps):
    """Continue is for what a run left, whatever dates that run had."""
    row_is(tab, state="stopped", last_outcome="interrupted", last_run={})
    q = press(tab, "#h-body .acct [data-do=run][data-action=resume]")
    assert "action=resume" in q and "year=" not in q, q
    release(apps[0])


def test_the_summary_get_new_for_a_gap_asks_for_the_chosen_dates(tab, apps):
    row_is(tab, state="gap", gaps=GAP_ROW)
    q = press(tab, "#h-body .summary [data-do=run][data-action=all]")
    assert "year=2026" in q, q
    release(apps[0])


def test_a_gaps_own_button_looks_in_the_gap_not_the_chosen_year(tab, apps):
    row_is(tab, state="gap", gaps=[{"after": "2025-03-01", "before": "2025-06-01", "missing": 1, "series": []}])
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "start=2025-03-01" in q and "end=2025-06-01" in q and "year=" not in q, q
    release(apps[0])


def test_a_sign_in_that_finishes_goes_on_with_its_own_dates_not_the_chosen_year(tab, apps):
    """An all-dates run is {} and stays all dates, as a run over 2025 stays 2025."""
    tab.wait_for_selector("#h-body .acct")
    for then, want in (("{}", False), ("{year: '2025'}", "year=2025"), ("{end: '2025-05-01'}", "end=2025-05-01")):
        tab.evaluate("window.__runs.length = 0; RUN.state = 'idle'")
        tab.evaluate("""then => { const r = ROWS[0];
            signInWaitEnded({app: r.app, account: r.account, provider: r.provider,
                             then: {action: 'all', scope: then, again: false}}, 'signed_in'); }""",
                     tab.evaluate("(" + then + ")"))
        q = asked(tab)
        assert "year=2026" not in q, q
        if want:
            assert want in q, q
        tab.evaluate("es && es.close(); es = null; RUN.state = 'idle'")


def test_a_run_pages_steps_are_that_runs_dates_in_the_page(tab, apps):
    """The step a finished run offers carries that run's dates, and none when it had none."""
    html = tab.evaluate("""() => [{}, {year: '2025'}, {end: '2025-05-01'}].map(s =>
        rerunStep({action: 'all', scope: s, again: false, outcome: {}}, 'k', 1, false))""")
    assert "data-year" not in html[0] and "data-start" not in html[0] and "data-end" not in html[0]
    assert 'data-year="2025"' in html[1]
    assert 'data-end="2025-05-01"' in html[2]


def test_a_step_with_only_a_to_date_keeps_it(tab, apps):
    tab.wait_for_selector("#h-body .acct")
    tab.evaluate("""() => { const r = ROWS[0], b = document.createElement('button');
        Object.assign(b.dataset, {key: keyOf(r), action: 'all', end: '2025-05-01'}); DO.run(b); }""")
    q = asked(tab)
    assert "end=2025-05-01" in q and "year=" not in q, q
    release(apps[0])


def test_a_stop_marked_done_asks_for_the_chosen_dates_and_says_what_is_left(tab, apps):
    row_is(tab, state="current", marked_done="2026-12-14T09:00:00", last_outcome="unlisted", last_run={})
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "year=2026" in q, q
    release(apps[0])


@pytest.mark.parametrize("outcome", ["closed", "interrupted", "failed", "stopped"])
def test_any_stop_marked_done_asks_for_the_chosen_dates_and_says_what_is_left(tab, apps, outcome):
    row_is(tab, state="current", marked_done="2026-12-14T09:00:00", last_outcome=outcome, last_run={})
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "year=2026" in q, q
    release(apps[0])


def test_the_summary_get_new_for_a_due_account_follows_its_row(tab, apps):
    row_is(tab, state="due", last_outcome="", age_days=40)
    q = press(tab, "#h-body .summary [data-do=run][data-action=all]")
    assert "year=2026" in q, q
    release(apps[0])


def test_the_summary_get_new_for_a_stop_marked_done_asks_for_the_chosen_dates(tab, apps):
    row_is(tab, state="due", last_outcome="unlisted", last_run={}, age_days=40)
    q = press(tab, "#h-body .summary [data-do=run][data-action=all]")
    assert "year=2026" in q, q
    release(apps[0])


def test_a_tab_left_open_sends_the_dates_chosen_since(tab, apps):
    """The page was drawn with 2026 saved. All dates was chosen in another tab."""
    row_is(tab, state="due", last_outcome="", age_days=40)
    tab.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'all', year: '2026'}))")
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "year=" not in q and "start=" not in q, q
    release(apps[0])


def test_the_accounts_button_sends_a_chosen_range(tab, apps):
    row_is(tab, state="due", last_outcome="", age_days=40)
    tab.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'range', start: '2026-01-01', end: '2026-06-30'}))")
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "start=2026-01-01" in q and "end=2026-06-30" in q and "year=" not in q, q
    release(apps[0])


GAP_ROW = [{"after": "2025-03-01", "before": "2025-06-01", "missing": 1, "series": []}]
NOTICE = "Some years may not have been read in full. Choose All dates on the account's page to read them."


def test_a_due_account_with_gaps_asks_for_the_chosen_dates_and_says_what_is_left(tab, apps):
    row_is(tab, state="due", last_outcome="", age_days=40, gaps=GAP_ROW)
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "year=2026" in q, q
    release(apps[0])


def test_a_round_of_get_new_for_all_asks_for_no_dates(tab, apps):
    row_is(tab, state="due", last_outcome="", age_days=40)
    tab.evaluate("startQueue()")
    q = asked(tab)
    assert "year=" not in q and "start=" not in q, q
    release(apps[0])


def test_the_notice_shows_with_dates_chosen_and_older_years_unfinished(tab, apps):
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE


def test_the_notice_shows_for_gaps_and_for_a_stop_marked_done(tab, apps):
    row_is(tab, state="due", last_outcome="", age_days=40, gaps=GAP_ROW)
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE
    row_is(tab, state="current", marked_done="2026-12-14T09:00:00", last_outcome="unlisted", gaps=[], last_run={})
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE


def test_the_notice_is_hidden_when_nothing_is_unfinished_or_all_dates_are_chosen(tab, apps):
    row_is(tab, state="due", last_outcome="", age_days=40, gaps=[])
    assert tab.locator("#h-body .acct [data-older]").count() == 0
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    tab.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'all'}))")
    tab.evaluate("renderAll()")
    assert tab.locator("#h-body .acct [data-older]").count() == 0


def test_the_notice_on_the_account_page_follows_the_dates_chosen(tab, apps):
    row_is(tab, state="due", last_outcome="", age_days=40, gaps=GAP_ROW)
    tab.evaluate("location.hash = '#/a/Shop%20Docs/primary'")
    tab.wait_for_selector("#view-account [data-do=run][data-action=all]")
    assert tab.is_visible("#olderhint") and tab.inner_text("#olderhint") == NOTICE
    tab.check("input[name=dates][value=all]", force=True)
    tab.dispatch_event("input[name=dates][value=all]", "change")
    assert tab.is_hidden("#olderhint")
    tab.check("input[name=dates][value=year]", force=True)
    tab.dispatch_event("input[name=dates][value=year]", "change")
    assert tab.is_visible("#olderhint")


def test_a_sign_in_on_the_list_asks_for_no_dates(tab, apps):
    row_is(tab, state="not_started", last_outcome="")
    tab.wait_for_selector("#h-body .acct [data-do=run][data-action=login]")
    assert tab.get_attribute("#h-body .acct [data-do=run][data-action=login]", "data-saved") is None
    tab.evaluate("DO.run(document.querySelector('#h-body .acct [data-do=run][data-action=login]'))")
    q = asked(tab)
    assert "action=login" in q and "year=" not in q, q
    release(apps[0])


def test_the_summary_of_an_interrupted_account_says_continue_and_sends_no_dates(tab, apps):
    """The button carries on the old list, so it is not called Get new."""
    row_is(tab, state="stopped", last_outcome="interrupted", last_run={})
    button = "#h-body .summary [data-do=run]"
    tab.wait_for_selector(button)
    assert tab.inner_text(button) == "Continue" and tab.get_attribute(button, "data-action") == "resume"
    q = press(tab, button)
    assert "action=resume" in q and "year=" not in q and "start=" not in q, q
    release(apps[0])


def test_the_summary_of_a_due_account_still_says_get_new(tab, apps):
    row_is(tab, state="due", last_outcome="", age_days=40)
    assert tab.inner_text("#h-body .summary [data-do=run]").strip() == "Get new"


def test_the_notice_stays_while_the_listing_note_says_not_whole(tab, apps):
    """A later successful run over 2026 leaves no stop outcome, but the list is still not whole."""
    row_is(tab, state="current", checked_quiet="2026-12-14T09:00:00", last_outcome="", gaps=[], older_unread=True)
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE
    row_is(tab, state="current", checked_quiet="2026-12-14T09:00:00", last_outcome="", gaps=[], older_unread=False)
    assert tab.locator("#h-body .acct [data-older]").count() == 0


def test_a_settled_gap_does_not_count_toward_the_notice(tab, apps):
    row_is(tab, state="gap", gaps=GAP_ROW, settled=True, older_unread=False, last_outcome="")
    assert tab.locator("#h-body .acct [data-older]").count() == 0
    row_is(tab, state="gap", gaps=GAP_ROW, settled=False, older_unread=False, last_outcome="")
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE


def test_the_notice_follows_dates_chosen_in_another_tab(tab, apps):
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE
    other = tab.context.new_page()
    other.goto(tab.url.split("#")[0])
    other.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'all'}))")
    tab.wait_for_function("document.querySelectorAll('#h-body .acct [data-older]').length === 0", timeout=10000)
    other.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'year', year: '2026'}))")
    tab.wait_for_selector("#h-body .acct [data-older]", timeout=10000)
    other.close()


def test_the_account_pages_notice_follows_the_choice_shown_not_another_tabs(tab, apps):
    """Get new documents there sends what is shown, so the notice follows that."""
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    tab.evaluate("location.hash = '#/a/Shop%20Docs/primary'")
    tab.wait_for_selector("#view-account [data-do=run][data-action=all]")
    assert tab.is_visible("#olderhint")
    other = tab.context.new_page()
    other.goto(tab.url.split("#")[0])
    other.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'all'}))")
    other.close()
    tab.wait_for_timeout(500)
    assert tab.is_visible("#olderhint"), "the page still shows One year, so it still says so"
    release(apps[0])


def test_a_browser_that_refuses_to_keep_the_dates_still_sends_them_and_keeps_the_notice(tab, apps):
    """Storage writes throw. The account page ran over One year, and the list must too."""
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    tab.evaluate("localStorage.removeItem('scope')")
    tab.evaluate("""() => { Storage.prototype.setItem = function () { throw new Error('refused'); }; }""")
    tab.evaluate("location.hash = '#/a/Shop%20Docs/primary'")
    tab.wait_for_selector("#view-account [data-do=run][data-action=all]")
    tab.evaluate("""() => { const y = document.querySelector('input[name=dates][value=year]');
        y.checked = true; y.dispatchEvent(new Event('change', {bubbles: true}));
        document.getElementById('year').value = '2025';
        document.getElementById('year').dispatchEvent(new Event('change', {bubbles: true})); }""")
    assert tab.evaluate("localStorage.getItem('scope')") is None
    tab.evaluate("location.hash = '#/'")
    tab.wait_for_selector("#h-body .acct")
    assert tab.inner_text("#h-body .acct [data-older]").startswith("Some years may not")
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "year=2025" in q, q
    release(apps[0])


def test_a_refused_write_leaves_an_older_stored_choice_behind_the_one_just_made(tab, apps):
    """Storage holds 2024, the write of 2025 is refused, and the list must send 2025."""
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    tab.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'year', year: '2024'}))")
    tab.evaluate("""() => { Storage.prototype.setItem = function () { throw new Error('refused'); }; }""")
    tab.evaluate("location.hash = '#/a/Shop%20Docs/primary'")
    tab.wait_for_selector("#view-account [data-do=run][data-action=all]")
    tab.evaluate("""() => { const y = document.querySelector('input[name=dates][value=year]');
        y.checked = true; y.dispatchEvent(new Event('change', {bubbles: true}));
        document.getElementById('year').value = '2025';
        document.getElementById('year').dispatchEvent(new Event('change', {bubbles: true})); }""")
    assert tab.evaluate("JSON.parse(localStorage.getItem('scope')).year") == "2024"
    tab.evaluate("location.hash = '#/'")
    tab.wait_for_selector("#h-body .acct")
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "year=2025" in q, q
    release(apps[0])


def test_another_tabs_choice_takes_over_from_this_pages_own(tab, apps):
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    tab.evaluate("location.hash = '#/a/Shop%20Docs/primary'")
    tab.wait_for_selector("#view-account [data-do=run][data-action=all]")
    tab.evaluate("""() => { const y = document.querySelector('input[name=dates][value=year]');
        y.checked = true; y.dispatchEvent(new Event('change', {bubbles: true}));
        document.getElementById('year').value = '2025';
        document.getElementById('year').dispatchEvent(new Event('change', {bubbles: true})); }""")
    other = tab.context.new_page()
    other.goto(tab.url.split("#")[0])
    other.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'year', year: '2023'}))")
    tab.wait_for_function("SCOPE_KEPT === null", timeout=10000)
    other.close()
    tab.evaluate("location.hash = '#/'")
    tab.wait_for_selector("#h-body .acct")
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "year=2023" in q, q
    release(apps[0])


def test_a_notice_changes_in_place_when_another_tab_changes_the_dates(tab, apps):
    """The focused button stays focused and an open More menu stays open."""
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    assert tab.inner_text("#h-body .acct [data-older]") == NOTICE
    button = "#h-body .acct [data-do=run][data-action=all]"
    tab.focus(button)
    tab.evaluate("document.querySelector('#h-body .acct').dataset.mark = 'same node'")
    other = tab.context.new_page()
    other.goto(tab.url.split("#")[0])
    other.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'all'}))")
    tab.wait_for_function("document.querySelectorAll('#h-body .acct [data-older]').length === 0", timeout=10000)
    assert tab.evaluate("document.activeElement === document.querySelector('#h-body .acct [data-do=run][data-action=all]')")
    assert tab.evaluate("document.querySelector('#h-body .acct').dataset.mark") == "same node"
    tab.click("#h-body .acct [data-do=menu]")
    tab.wait_for_selector("[role=menu]")
    other.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'year', year: '2026'}))")
    tab.wait_for_selector("#h-body .acct [data-older]", timeout=10000)
    assert tab.is_visible("[role=menu]"), "the open menu was closed by the redraw"
    other.close()


def pick_year(tab, year):
    tab.evaluate("""y => { const r = document.querySelector('input[name=dates][value=year]');
        r.checked = true; r.dispatchEvent(new Event('change', {bubbles: true}));
        document.getElementById('year').value = y;
        document.getElementById('year').dispatchEvent(new Event('change', {bubbles: true})); }""", year)


def test_a_choice_storage_took_is_not_kept_over_another_tabs_before_its_event(tab, apps):
    """This page chose All dates, another tab then stored 2026, and no event has come yet."""
    row_is(tab, state="due", last_outcome="", age_days=40)
    tab.evaluate("location.hash = '#/a/Shop%20Docs/primary'")
    tab.wait_for_selector("#view-account [data-do=run][data-action=all]")
    tab.evaluate("""() => { const r = document.querySelector('input[name=dates][value=all]');
        r.checked = true; r.dispatchEvent(new Event('change', {bubbles: true})); }""")
    assert tab.evaluate("SCOPE_KEPT") is None
    tab.evaluate("localStorage.setItem('scope', JSON.stringify({by: 'year', year: '2026'}))")
    tab.evaluate("location.hash = '#/'")
    tab.wait_for_selector("#h-body .acct")
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "year=2026" in q, q
    release(apps[0])


def test_another_tab_clearing_storage_takes_the_kept_choice_and_the_notice_away(tab, apps):
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={})
    tab.evaluate("""() => { Storage.prototype.setItem = function () { throw new Error('refused'); }; }""")
    tab.evaluate("location.hash = '#/a/Shop%20Docs/primary'")
    tab.wait_for_selector("#view-account [data-do=run][data-action=all]")
    pick_year(tab, "2025")
    tab.evaluate("location.hash = '#/'")
    tab.wait_for_selector("#h-body .acct [data-older]")
    assert tab.evaluate("SCOPE_KEPT.year") == "2025"
    other = tab.context.new_page()
    other.goto(tab.url.split("#")[0])
    other.evaluate("localStorage.clear()")
    tab.wait_for_function("SCOPE_KEPT === null", timeout=10000)
    tab.wait_for_function("document.querySelectorAll('#h-body .acct [data-older]').length === 0", timeout=10000)
    other.close()
    q = press(tab, "#h-body .acct [data-do=run][data-action=all]")
    assert "year=" not in q, q
    release(apps[0])


def test_a_first_shell_has_no_notice(tab, apps):
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={}, shell=True)
    assert tab.locator("#h-body .acct [data-older]").count() == 0
    row_is(tab, state="stopped", last_outcome="unlisted", last_run={}, shell=False)
    assert tab.locator("#h-body .acct [data-older]").count() == 1
