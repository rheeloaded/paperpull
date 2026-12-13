"""The sign-in browser, chosen in the panel (#302).

Settings chooses one for every account that follows it, an account's More
menu one for that account alone, and either is written into the account's
config as its "browser" setting (#222), so the command line and a run read
the same one. The panel's settings keep only Settings' choice and which
accounts have one of their own. A value a config names that Settings never
wrote, one set by hand, is kept and listed as that account's own. Only the
values the setting already takes are accepted. Not on PaperPull Server.

The endpoints are called directly, the way the rest of this suite does.
Every folder is a throwaway one under tmp_path, and every name is invented.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
pytest.importorskip("fastapi")
from fastapi import HTTPException            # noqa: E402


class _Req:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


def install(root: Path, name: str, accounts=("primary",), browser=None) -> Path:
    d = root / name
    d.mkdir(parents=True)
    for account in accounts:
        cfg_name = "config.json" if account == "primary" else "config.%s.json" % account
        cfg = {"output_dir": ".", "cdp_url": "http://127.0.0.1:%d" % (9400 + len(account))}
        if browser is not None:
            cfg["browser"] = browser
        (d / cfg_name).write_text(json.dumps(cfg), encoding="utf-8")
    return d


@pytest.fixture
def apps(tmp_path, monkeypatch):
    root = tmp_path / "PaperPull"
    found = {"Chase Statements": install(root, "Chase Statements", ("primary", "spouse")),
             "Target Receipts": install(root, "Target Receipts"),
             "Amex Statements": install(root, "Amex Statements", browser="bundled")}
    metas = {name: {"name": name, "dir": str(d), "accounts": app_module._accounts(d)}
             for name, d in found.items()}
    monkeypatch.setattr(app_module, "discover_apps", lambda: metas)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    monkeypatch.delenv("PAPERPULL_SERVER", raising=False)
    monkeypatch.setattr(app_module, "_settings_path",
                        lambda: tmp_path / "panel" / "settings.json")
    from paperpull_core import browser
    monkeypatch.setattr(browser, "installed_brands", lambda: ["edge", "chrome"])
    monkeypatch.setattr(browser, "debug_port_holder", lambda port, timeout=1.5: None)
    return found


def save(value):
    return asyncio.run(app_module.api_browser_save(_Req({"browser": value})))


def save_account(app, account, value):
    return asyncio.run(app_module.api_browser_account(
        _Req({"app": app, "account": account, "browser": value})))


def browser_of(d: Path, name="config.json"):
    return json.loads((d / name).read_text(encoding="utf-8")).get("browser")


def test_the_choices_are_automatic_and_the_brands_installed_here(apps):
    got = app_module.api_browser()
    assert got["browser"] == "auto"
    assert [c["value"] for c in got["choices"]] == ["auto", "edge", "chrome"]
    assert got["choices"][0]["name"] == "Automatic"


def test_settings_writes_its_choice_into_every_account_that_follows_it(apps):
    got = save("chrome")
    assert got["written"] == 3
    assert browser_of(apps["Chase Statements"]) == "chrome"
    assert browser_of(apps["Chase Statements"], "config.spouse.json") == "chrome"
    assert browser_of(apps["Target Receipts"]) == "chrome"
    # Each config's copy is kept before it is written.
    assert list((apps["Target Receipts"] / "Backups").glob("browser-*/config.json"))
    assert app_module._read_settings()[app_module.BROWSER_KEY] == "chrome"
    assert app_module.api_browser()["browser"] == "chrome"


def test_a_value_set_by_hand_is_kept_and_listed_as_that_accounts_own(apps):
    got = save("chrome")
    assert browser_of(apps["Amex Statements"]) == "bundled"
    assert got["kept"] == ["Amex"]
    own = app_module.api_browser()["own"]
    assert [(o["app"], o["browser"]) for o in own] == [("Amex Statements", "bundled")]
    # And still kept when Settings changes again.
    save("edge")
    assert browser_of(apps["Amex Statements"]) == "bundled"
    assert browser_of(apps["Target Receipts"]) == "edge"


def test_an_account_with_one_of_its_own_keeps_it_when_settings_changes(apps):
    got = save_account("Target Receipts", "primary", "edge")
    assert got["written"] and not got["follows"]
    assert browser_of(apps["Target Receipts"]) == "edge"
    save("chrome")
    assert browser_of(apps["Target Receipts"]) == "edge"
    assert browser_of(apps["Chase Statements"]) == "chrome"
    account = app_module.api_browser(app="Target Receipts", account="primary")["account"]
    assert account == {"app": "Target Receipts", "account": "primary", "browser": "edge",
                       "follows": False, "unsettled": False, "has_config": True}


def test_same_as_settings_follows_settings_again(apps):
    save("chrome")
    save_account("Chase Statements", "spouse", "edge")
    got = save_account("Chase Statements", "spouse", "same")
    assert got["follows"] and got["browser"] == "chrome"
    assert browser_of(apps["Chase Statements"], "config.spouse.json") == "chrome"
    save("auto")
    assert browser_of(apps["Chase Statements"], "config.spouse.json") == "auto"


def test_one_persons_choice_leaves_the_other_person_alone(apps):
    save_account("Chase Statements", "spouse", "edge")
    assert browser_of(apps["Chase Statements"], "config.spouse.json") == "edge"
    assert browser_of(apps["Chase Statements"]) is None


@pytest.mark.parametrize("value", ["firefox", "/usr/bin/chrome", "", None, 3, ["chrome"], "same"])
def test_settings_takes_only_a_value_the_setting_takes(apps, value):
    with pytest.raises(HTTPException) as refused:
        save(value)
    assert refused.value.status_code == 400
    assert "auto" in refused.value.detail and "opera" in refused.value.detail
    assert app_module.BROWSER_KEY not in app_module._read_settings()
    assert browser_of(apps["Target Receipts"]) is None


@pytest.mark.parametrize("value", ["safari", "Chrome --no-sandbox", "", None])
def test_an_accounts_choice_takes_only_a_value_the_setting_takes(apps, value):
    with pytest.raises(HTTPException) as refused:
        save_account("Target Receipts", "primary", value)
    assert refused.value.status_code == 400
    assert browser_of(apps["Target Receipts"]) is None


def test_a_value_is_written_as_the_core_reads_it(apps):
    save_account("Target Receipts", "primary", "  Chrome ")
    assert browser_of(apps["Target Receipts"]) == "chrome"


def test_an_account_the_panel_did_not_find_is_refused(apps):
    with pytest.raises(HTTPException) as refused:
        save_account("Target Receipts", "../elsewhere", "chrome")
    assert refused.value.status_code == 404
    with pytest.raises(HTTPException):
        save_account("Nobody Statements", "primary", "chrome")


def test_an_account_whose_run_is_going_is_not_changed(apps, monkeypatch):
    monkeypatch.setitem(app_module._RUNS, ("Target Receipts", "primary"), {"action": "all"})
    with pytest.raises(HTTPException) as refused:
        save_account("Target Receipts", "primary", "chrome")
    assert refused.value.status_code == 409
    assert browser_of(apps["Target Receipts"]) is None


def test_a_window_open_on_the_port_is_said_to_close_first(apps, monkeypatch):
    from paperpull_core import browser
    monkeypatch.setattr(browser, "debug_port_holder", lambda port, timeout=1.5: "Edg/131.0")
    got = save_account("Target Receipts", "primary", "chrome")
    assert len(got["close_first"]) == 1
    assert "Close it before the next sign-in" in got["close_first"][0]
    assert "Target" in got["close_first"][0]
    many = save("edge")
    assert len(many["close_first"]) == 2
    # Nothing is said when the value did not change.
    assert save_account("Target Receipts", "primary", "chrome")["close_first"] == []


def test_nothing_is_said_of_a_port_nobody_holds(apps):
    assert save_account("Target Receipts", "primary", "chrome")["close_first"] == []


@pytest.mark.parametrize("call", [
    lambda: app_module._desktop_only(),
])
def test_the_server_offers_no_choice(apps, monkeypatch, call):
    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    monkeypatch.setattr(app_module.server_mode, "enabled", lambda: True)
    with pytest.raises(HTTPException) as refused:
        call()
    assert refused.value.status_code == 404


def test_the_routes_are_desktop_only():
    wanted = {("GET", "/api/browser"), ("POST", "/api/browser"), ("POST", "/api/browser/account")}
    seen = set()
    for route in app_module.app.routes:
        for method in getattr(route, "methods", None) or ():
            if (method, getattr(route, "path", "")) in wanted:
                deps = {d.call for d in route.dependant.dependencies}
                assert app_module._desktop_only in deps, route.path
                seen.add((method, route.path))
    assert seen == wanted


def test_a_new_install_follows_the_choice_in_settings(apps, tmp_path):
    cfg = tmp_path / "new" / "config.json"
    cfg.parent.mkdir()
    cfg.write_text("{}", encoding="utf-8")
    app_module._browser_for_new(cfg)
    assert json.loads(cfg.read_text()) == {"browser": "auto"}, "nothing chosen in Settings yet"
    save("edge")
    app_module._browser_for_new(cfg)
    assert json.loads(cfg.read_text()) == {"browser": "edge"}


def test_a_new_install_on_the_server_is_left_alone(apps, tmp_path, monkeypatch):
    save("edge")
    monkeypatch.setattr(app_module.server_mode, "enabled", lambda: True)
    cfg = tmp_path / "new" / "config.json"
    cfg.parent.mkdir()
    cfg.write_text("{}", encoding="utf-8")
    app_module._browser_for_new(cfg)
    assert json.loads(cfg.read_text()) == {}


def test_a_choice_no_longer_installed_is_shown_as_it_is(apps):
    save_account("Target Receipts", "primary", "opera")
    got = app_module.api_browser(app="Target Receipts", account="primary")
    opera = [c for c in got["choices"] if c["value"] == "opera"]
    assert opera and opera[0]["installed"] is False


def test_a_failed_config_write_keeps_settings_where_it_was_and_a_retry_finishes(apps, monkeypatch):
    save("chrome")
    real = app_module._write_config
    broken = str(apps["Target Receipts"])

    def write(cfg_path, *a, **k):
        if str(cfg_path).startswith(broken):
            return False
        return real(cfg_path, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", write)
    with pytest.raises(HTTPException) as e:
        save("edge")
    assert e.value.status_code == 500
    assert app_module._read_settings()[app_module.BROWSER_KEY] == "chrome"
    monkeypatch.setattr(app_module, "_write_config", real)
    got = save("edge")
    # The first try put back what it wrote, so this one writes every account.
    assert got["written"] == 3
    assert app_module._read_settings()[app_module.BROWSER_KEY] == "edge"
    assert browser_of(apps["Target Receipts"]) == "edge"
    assert browser_of(apps["Chase Statements"]) == "edge"
    assert [o["app"] for o in app_module.api_browser()["own"]] == ["Amex Statements"]


def test_two_saves_at_once_keep_both_accounts_own_choice(apps, monkeypatch):
    import threading
    import time
    real = app_module._read_settings

    def slow(strict=False):
        data = real(strict)
        time.sleep(0.3)
        return data

    monkeypatch.setattr(app_module, "_read_settings", slow)
    errors = []

    def go(app, value):
        try:
            save_account(app, "primary", value)
        except Exception as e:      # pragma: no cover
            errors.append(e)

    threads = [threading.Thread(target=go, args=a)
               for a in (("Target Receipts", "edge"), ("Chase Statements", "chrome"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert app_module._browser_own(real()) == {("Target Receipts", "primary"),
                                               ("Chase Statements", "primary")}


def test_a_new_person_after_an_accounts_own_choice_follows_automatic(apps, tmp_path):
    save_account("Target Receipts", "primary", "chrome")
    cfg = tmp_path / "new" / "config.json"
    cfg.parent.mkdir()
    cfg.write_text(json.dumps({"browser": "chrome", "output_dir": "."}), encoding="utf-8")
    app_module._browser_for_new(cfg)
    assert json.loads(cfg.read_text())["browser"] == "auto"
    assert json.loads(cfg.read_text())["output_dir"] == "."


def test_a_hand_edited_account_is_shown_as_its_own_before_any_save(apps):
    (apps["Target Receipts"] / "config.json").write_text(
        json.dumps({"output_dir": ".", "browser": "brave"}), encoding="utf-8")
    app_module._write_settings({app_module.BROWSER_KEY: "chrome"})
    got = app_module.api_browser(app="Target Receipts", account="primary")
    assert got["account"]["follows"] is False
    assert got["account"]["browser"] == "brave"
    assert ("Target Receipts", "brave") in [(o["app"], o["browser"]) for o in got["own"]]


def test_a_hand_edited_browser_survives_two_global_saves(apps):
    (apps["Target Receipts"] / "config.json").write_text(
        json.dumps({"output_dir": ".", "browser": "edge"}), encoding="utf-8")
    app_module._write_settings({app_module.BROWSER_KEY: "chrome"})
    save("edge")
    # Found and recorded by the first save, though it already matched.
    assert ("Target Receipts", "primary") in app_module._browser_own(app_module._read_settings())
    save("opera")
    assert browser_of(apps["Target Receipts"]) == "edge"


def test_a_failed_save_puts_every_config_back_so_the_next_one_reaches_all(apps, monkeypatch):
    for d in (apps["Chase Statements"], apps["Target Receipts"]):
        for f in d.glob("config*.json"):
            c = json.loads(f.read_text())
            c["browser"] = "chrome"
            f.write_text(json.dumps(c))
    app_module._write_settings({app_module.BROWSER_KEY: "chrome"})
    real = app_module._write_config
    broken = str(apps["Target Receipts"])

    def write(cfg_path, key, value, *a, **k):
        if str(cfg_path).startswith(broken) and value == "edge":
            return False
        return real(cfg_path, key, value, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", write)
    with pytest.raises(HTTPException):
        save("edge")
    # Nothing changed, in the settings or in any config.
    assert app_module._browser_global() == "chrome"
    assert browser_of(apps["Chase Statements"]) == "chrome"
    assert browser_of(apps["Chase Statements"], "config.spouse.json") == "chrome"
    monkeypatch.setattr(app_module, "_write_config", real)
    save("opera")
    assert browser_of(apps["Chase Statements"]) == "opera"
    assert browser_of(apps["Target Receipts"]) == "opera"
    assert [o["app"] for o in app_module.api_browser()["own"]] == ["Amex Statements"]


def test_a_retry_after_a_partial_failure_still_says_to_close_the_window(apps, monkeypatch):
    for d in (apps["Chase Statements"], apps["Target Receipts"]):
        for f in d.glob("config*.json"):
            c = json.loads(f.read_text())
            c["browser"] = "chrome"
            f.write_text(json.dumps(c))
    app_module._write_settings({app_module.BROWSER_KEY: "chrome"})
    from paperpull_core import browser
    monkeypatch.setattr(browser, "debug_port_holder", lambda port, timeout=1.5: "chrome")
    real = app_module._write_config
    broken = str(apps["Target Receipts"])

    def write(cfg_path, key, value, *a, **k):
        if str(cfg_path).startswith(broken) and value == "edge":
            return False
        return real(cfg_path, key, value, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", write)
    with pytest.raises(HTTPException):
        save("edge")
    monkeypatch.setattr(app_module, "_write_config", real)
    got = save("edge")
    assert got["written"] == 3 and len(got["close_first"]) == 3


def test_a_restore_that_fails_is_said_by_the_accounts_number_never_a_path(apps, monkeypatch):
    app_module._write_settings({app_module.BROWSER_KEY: "auto"})
    for f in list(apps["Amex Statements"].glob("config*.json")):
        f.write_text(json.dumps({"output_dir": ".", "browser": "auto"}))
    real = app_module._write_config
    broken = str(apps["Target Receipts"])

    def write(cfg_path, key, value, *a, **k):
        if str(cfg_path).startswith(broken) and value == "edge":
            return False
        if value in ("auto", "") and "browser-restored" in str(k.get("why", "")):
            return False
        return real(cfg_path, key, value, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", write)
    with pytest.raises(HTTPException) as e:
        save("edge")
    assert "Account" in e.value.detail and str(apps["Chase Statements"]) not in e.value.detail


def _follow(apps, value="chrome"):
    for d in (apps["Chase Statements"], apps["Target Receipts"]):
        for f in d.glob("config*.json"):
            c = json.loads(f.read_text())
            c["browser"] = value
            f.write_text(json.dumps(c))
    app_module._write_settings({app_module.BROWSER_KEY: value})


def _break(monkeypatch, app_dir, value="edge", restore=False):
    real = app_module._write_config

    def write(cfg_path, key, v, *a, **k):
        if str(cfg_path).startswith(str(app_dir)) and v == value:
            return False
        if restore and "restored" in str(k.get("why", "")):
            return False
        return real(cfg_path, key, v, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", write)
    return real


def test_a_restore_that_fails_is_unsettled_and_the_retry_writes_it_as_a_follower(apps, monkeypatch):
    _follow(apps)
    real = _break(monkeypatch, apps["Target Receipts"], restore=True)
    # The restore of the account written first fails too.
    with pytest.raises(HTTPException) as e:
        save("edge")
    assert "unsettled" in e.value.detail and "stayed as it was" in e.value.detail
    s = app_module._read_settings()
    assert s[app_module.BROWSER_KEY] == "chrome"
    here = app_module._marks_root()
    assert sorted(s[app_module.BROWSER_UNSETTLED_KEY]) == [
        "Chase Statements\nprimary\n" + here, "Chase Statements\nspouse\n" + here]
    assert {m["by"] for m in s[app_module.BROWSER_UNSETTLED_KEY].values()} == {"global"}
    got = app_module.api_browser()
    assert [o["app"] for o in got["unsettled"]] == ["Chase Statements"] * 2
    assert "Chase Statements" not in [o["app"] for o in got["own"]]
    monkeypatch.setattr(app_module, "_write_config", real)
    save("opera")
    assert browser_of(apps["Chase Statements"]) == "opera"
    assert browser_of(apps["Chase Statements"], "config.spouse.json") == "opera"
    s = app_module._read_settings()
    assert app_module.BROWSER_UNSETTLED_KEY not in s
    assert [o["app"] for o in app_module.api_browser()["own"]] == ["Amex Statements"]


def test_a_final_settings_write_that_fails_reports_the_rollback_and_never_drops_it(apps, monkeypatch):
    _follow(apps)
    real_write = app_module._write_settings
    real = app_module._write_config

    def write_config(cfg_path, key, v, *a, **k):
        if "restored" in str(k.get("why", "")) and str(cfg_path).startswith(str(apps["Chase Statements"])):
            return False
        return real(cfg_path, key, v, *a, **k)

    def write_settings(data):
        if data.get(app_module.BROWSER_KEY) == "edge":
            raise OSError("disk full")
        real_write(data)

    monkeypatch.setattr(app_module, "_write_config", write_config)
    monkeypatch.setattr(app_module, "_write_settings", write_settings)
    with pytest.raises(HTTPException) as e:
        save("edge")
    assert "unsettled" in e.value.detail
    assert app_module._browser_unsettled() == {("Chase Statements", "primary"),
                                               ("Chase Statements", "spouse")}
    monkeypatch.setattr(app_module, "_write_config", real)
    monkeypatch.setattr(app_module, "_write_settings", real_write)
    save("edge")
    assert [o["app"] for o in app_module.api_browser()["own"]] == ["Amex Statements"]
    assert browser_of(apps["Chase Statements"]) == "edge"


def test_a_failed_save_says_the_global_choice_stayed_and_a_hand_edit_was_recorded(apps, monkeypatch):
    _follow(apps)
    (apps["Chase Statements"] / "config.spouse.json").write_text(
        json.dumps({"output_dir": ".", "browser": "brave"}))
    _break(monkeypatch, apps["Target Receipts"])
    with pytest.raises(HTTPException) as e:
        save("edge")
    assert "stayed as it was" in e.value.detail and "recorded as its own" in e.value.detail
    s = app_module._read_settings()
    assert s[app_module.BROWSER_KEY] == "chrome"
    assert ["Chase Statements", "spouse", app_module._marks_root()] in s[app_module.BROWSER_OWN_KEY]


def test_turning_update_checks_off_during_a_browser_save_survives(apps, monkeypatch):
    import threading
    _follow(apps)
    app_module._write_settings({app_module.BROWSER_KEY: "chrome", "update_check": True,
                                "update_latest": {"version": "9.9.9"}})
    gate, inside = threading.Event(), threading.Event()
    real = app_module._browser_held

    def held(meta, account):
        inside.set()
        gate.wait(5)
        return real(meta, account)

    monkeypatch.setattr(app_module, "_browser_held", held)
    t = threading.Thread(target=lambda: save("edge"))
    t.start()
    assert inside.wait(5)
    asyncio.run(app_module.api_update_setting(_Req({"check": False})))
    gate.set()
    t.join()
    s = app_module._read_settings()
    assert s["update_check"] is False and "update_latest" not in s
    assert s[app_module.BROWSER_KEY] == "edge"


def _hold_the_save(monkeypatch):
    """A save that stops inside its first config write until released."""
    import threading
    gate, inside = threading.Event(), threading.Event()
    real = app_module._browser_write

    def write(meta, account, value, stamp):
        inside.set()
        assert gate.wait(10)
        return real(meta, account, value, stamp)

    monkeypatch.setattr(app_module, "_browser_write", write)
    return gate, inside


def test_a_person_added_while_a_save_waits_is_not_left_on_the_old_browser(apps, monkeypatch):
    import threading
    _follow(apps)
    gate, inside = _hold_the_save(monkeypatch)
    t = threading.Thread(target=lambda: save("edge"))
    t.start()
    assert inside.wait(10)
    m = threading.Thread(target=lambda: app_module._make_account(
        apps["Target Receipts"], "newperson", ""))
    m.start()
    m.join(0.3)
    assert m.is_alive(), "the person is made after the save, not during it"
    gate.set()
    t.join(10)
    m.join(10)
    assert browser_of(apps["Target Receipts"], "config.newperson.json") == "edge"


def test_a_provider_installed_while_a_save_waits_gets_the_browser_it_chose(apps, monkeypatch, tmp_path):
    import threading
    _follow(apps)
    gate, inside = _hold_the_save(monkeypatch)
    t = threading.Thread(target=lambda: save("edge"))
    t.start()
    assert inside.wait(10)
    root = tmp_path / "installs"
    root.mkdir()
    m = threading.Thread(target=lambda: app_module.create_install(root, "ezpassva"))
    m.start()
    m.join(0.5)
    assert m.is_alive(), "the config is made after the save"
    gate.set()
    t.join(10)
    m.join(10)
    made = root / next(p["folder"] for p in app_module.list_providers() if p["slug"] == "ezpassva")
    assert browser_of(made) == "edge"


def test_the_template_copy_does_not_wait_for_a_save(apps, monkeypatch, tmp_path):
    """Only the config step takes the lock, so the copy of the template is
    done while a save is still waiting."""
    import threading
    _follow(apps)
    gate, inside = _hold_the_save(monkeypatch)
    t = threading.Thread(target=lambda: save("edge"))
    t.start()
    assert inside.wait(10)
    root = tmp_path / "installs"
    root.mkdir()
    reached = threading.Event()
    real = app_module._copy_file

    def copy(src, dst):
        if Path(dst).name == "config.json":
            reached.set()
        return real(src, dst)

    monkeypatch.setattr(app_module, "_copy_file", copy)
    m = threading.Thread(target=lambda: app_module.create_install(root, "ezpassva"))
    m.start()
    m.join(0.5)
    assert any(root.rglob("*.py")) and not reached.is_set()
    gate.set()
    t.join(10)
    m.join(10)
    assert reached.is_set()


def test_adding_a_person_or_provider_never_takes_a_lock_on_the_event_loop():
    import inspect
    for fn in (app_module.api_account, app_module.api_create):
        src = inspect.getsource(fn)
        assert "_BROWSER_SETTINGS" not in src
        assert "to_thread.run_sync" in src


def test_what_is_about_to_change_is_written_down_before_any_config(apps, monkeypatch):
    _follow(apps)
    seen = []
    real = app_module._browser_write

    def write(meta, account, value, stamp):
        seen.append(sorted(app_module._read_settings().get(app_module.BROWSER_UNSETTLED_KEY, [])))
        return real(meta, account, value, stamp)

    monkeypatch.setattr(app_module, "_browser_write", write)
    save("edge")
    assert seen and all(len(x) == 3 for x in seen)
    assert app_module.BROWSER_UNSETTLED_KEY not in app_module._read_settings()


def test_a_save_that_cannot_write_it_down_touches_no_config(apps, monkeypatch):
    _follow(apps)
    real = app_module._write_settings

    def write(data):
        if app_module.BROWSER_UNSETTLED_KEY in data:
            raise OSError("disk full")
        real(data)

    monkeypatch.setattr(app_module, "_write_settings", write)
    with pytest.raises(HTTPException) as e:
        save("edge")
    assert browser_of(apps["Target Receipts"]) == "chrome"
    assert "disk" not in e.value.detail


class _Crash(BaseException):
    pass


def test_a_crash_after_the_configs_leaves_them_unsettled_never_own(apps, monkeypatch):
    _follow(apps)
    real = app_module._write_settings

    def write(data):
        if data.get(app_module.BROWSER_KEY) == "edge":
            raise _Crash()
        real(data)

    monkeypatch.setattr(app_module, "_write_settings", write)
    with pytest.raises(_Crash):
        save("edge")
    monkeypatch.setattr(app_module, "_write_settings", real)
    assert browser_of(apps["Target Receipts"]) == "edge"
    got = app_module.api_browser(app="Target Receipts", account="primary")
    assert got["account"]["unsettled"] and got["account"]["follows"] is False
    assert [o["app"] for o in got["own"]] == ["Amex Statements"]
    assert len(got["unsettled"]) == 3
    save("opera")
    assert browser_of(apps["Target Receipts"]) == "opera"
    assert app_module.BROWSER_UNSETTLED_KEY not in app_module._read_settings()
    assert [o["app"] for o in app_module.api_browser()["own"]] == ["Amex Statements"]


def test_when_the_put_back_and_every_later_settings_write_fail_they_stay_unsettled(apps, monkeypatch):
    _follow(apps)
    real_settings, real_config = app_module._write_settings, app_module._write_config
    calls = []

    def write_settings(data):
        # The record of the hand-edited account and the note of what is
        # about to change get through, and nothing after them.
        if app_module.BROWSER_UNSETTLED_KEY in data and not calls:
            calls.append(1)
            return real_settings(data)
        if app_module.BROWSER_UNSETTLED_KEY not in data and not calls:
            return real_settings(data)
        raise OSError("disk full")

    def write_config(cfg_path, key, v, *a, **k):
        if "restored" in str(k.get("why", "")):
            return False
        return real_config(cfg_path, key, v, *a, **k)

    monkeypatch.setattr(app_module, "_write_settings", write_settings)
    monkeypatch.setattr(app_module, "_write_config", write_config)
    with pytest.raises(HTTPException) as e:
        save("edge")
    assert "unsettled" in e.value.detail and "disk" not in e.value.detail
    monkeypatch.setattr(app_module, "_write_settings", real_settings)
    monkeypatch.setattr(app_module, "_write_config", real_config)
    assert len(app_module.api_browser()["unsettled"]) == 3
    assert [o["app"] for o in app_module.api_browser()["own"]] == ["Amex Statements"]
    save("edge")
    assert [o["app"] for o in app_module.api_browser()["own"]] == ["Amex Statements"]


def test_a_retry_that_finds_an_unsettled_account_already_changed_still_warns(apps, monkeypatch):
    _follow(apps)
    real = app_module._write_config

    def write_config(cfg_path, key, v, *a, **k):
        if "restored" in str(k.get("why", "")) and str(cfg_path).startswith(str(apps["Chase Statements"])):
            return False
        if str(cfg_path).startswith(str(apps["Target Receipts"])) and v == "edge":
            return False
        return real(cfg_path, key, v, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", write_config)
    with pytest.raises(HTTPException):
        save("edge")
    monkeypatch.setattr(app_module, "_write_config", real)
    from paperpull_core import browser
    monkeypatch.setattr(browser, "debug_port_holder", lambda port, timeout=1.5: "chrome")
    got = save("edge")
    # The two Chase configs were left on Edge, and the Target one written now.
    assert len(got["close_first"]) == 3


def test_a_failed_save_names_the_account_by_number_and_provider_only(apps, monkeypatch):
    _follow(apps)
    _break(monkeypatch, apps["Chase Statements"] / "config.spouse.json")
    # Break the spouse config alone, which a person's label names.
    real = app_module._write_config

    def write(cfg_path, key, v, *a, **k):
        if Path(cfg_path).name == "config.spouse.json" and v == "edge":
            return False
        return real(cfg_path, key, v, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", write)
    with pytest.raises(HTTPException) as e:
        save("edge")
    msg = e.value.detail
    assert "account" in msg and "Chase" in msg
    assert "spouse" not in msg and str(apps["Chase Statements"]) not in msg
    assert "settings.json" not in msg
    # Nothing was lost, so it may say no account was left changed.
    assert "no account was left changed" in msg


def test_a_lost_account_is_not_said_to_be_left_unchanged(apps, monkeypatch):
    _follow(apps)
    _break(monkeypatch, apps["Target Receipts"], restore=True)
    with pytest.raises(HTTPException) as e:
        save("edge")
    assert "no account was left changed" not in e.value.detail
    assert "unsettled" in e.value.detail


def test_an_account_whose_config_is_not_an_object_is_left_out_and_said_once(apps):
    _follow(apps)
    (apps["Target Receipts"] / "config.json").write_text("[1, 2]", encoding="utf-8")
    got = save("edge")
    assert len(got["unreadable"]) == 1 and "could not be read" in got["unreadable"][0]
    assert "Target" not in got["unreadable"][0]
    assert ("Target Receipts", "primary") not in app_module._browser_own()
    assert browser_of(apps["Chase Statements"]) == "edge"


def test_an_unreadable_settings_file_is_never_written_over(apps):
    path = app_module._settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")
    with pytest.raises(OSError) as e:
        app_module._update_settings(lambda d: d.__setitem__("update_check", True))
    assert str(path) not in str(e.value)
    assert path.read_text(encoding="utf-8") == "{ not json"
    path.unlink()
    assert app_module._update_settings(lambda d: d.__setitem__("update_check", True))


def test_a_new_person_whose_browser_cannot_be_written_is_not_left_on_the_copied_one(apps, monkeypatch):
    save_account("Target Receipts", "primary", "chrome")
    monkeypatch.setattr(app_module, "_browser_for_new", lambda config: False)
    with pytest.raises(HTTPException):
        app_module._make_account(apps["Target Receipts"], "newperson", "")
    assert not (apps["Target Receipts"] / "config.newperson.json").exists()


def test_a_single_account_whose_settings_cannot_be_written_is_put_back(apps, monkeypatch):
    real = app_module._write_settings
    seen = []

    def write(data):
        seen.append(1)
        if len(seen) > 1:
            raise OSError("disk full")
        real(data)

    monkeypatch.setattr(app_module, "_write_settings", write)
    with pytest.raises(HTTPException) as e:
        save_account("Target Receipts", "primary", "chrome")
    assert "disk" not in e.value.detail
    assert browser_of(apps["Target Receipts"]) is None
    monkeypatch.setattr(app_module, "_write_settings", real)
    # Left marked, which only has the next save write it again.
    save("edge")
    assert app_module.BROWSER_UNSETTLED_KEY not in app_module._read_settings()


def test_the_panel_shows_an_unsettled_account(apps):
    page = (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text(encoding="utf-8")
    html = (Path(__file__).resolve().parents[1] / "static" / "index.html").read_text(encoding="utf-8")
    assert "unsettled" in page and "unsettled" in html


def test_two_requests_adding_the_same_person_never_write_over_the_first(apps, monkeypatch):
    import threading
    gate, inside = threading.Event(), threading.Event()
    real = app_module._browser_for_new

    def held(config):
        inside.set()
        assert gate.wait(10)
        return real(config)

    monkeypatch.setattr(app_module, "_browser_for_new", held)
    errors = []
    a = threading.Thread(target=lambda: app_module._make_account(
        apps["Target Receipts"], "newperson", "First Owner"))
    a.start()
    assert inside.wait(10)

    def second():
        try:
            app_module._make_account(apps["Target Receipts"], "newperson", "Second Owner")
        except HTTPException as e:
            errors.append(e)

    b = threading.Thread(target=second)
    b.start()
    b.join(0.3)
    assert b.is_alive()
    gate.set()
    a.join(10)
    b.join(10)
    assert [e.status_code for e in errors] == [409]
    assert "already has a person called newperson" in errors[0].detail
    cfg = json.loads((apps["Target Receipts"] / "config.newperson.json").read_text())
    assert cfg["owner"] == "First Owner"


def test_an_install_another_request_made_meanwhile_is_never_written_over(apps, monkeypatch, tmp_path):
    root = tmp_path / "installs"
    root.mkdir()
    real = app_module._copy_file
    folder = next(p["folder"] for p in app_module.list_providers() if p["slug"] == "ezpassva")
    first_copy = {}

    def copy_then_other(src, dst):
        r = real(src, dst)
        if not first_copy:
            first_copy[1] = 1
            (root / folder / "config.json").write_text('{"made": "by another request"}',
                                                       encoding="utf-8")
        return r

    monkeypatch.setattr(app_module, "_copy_file", copy_then_other)
    assert app_module.create_install(root, "ezpassva") == "exists"
    assert json.loads((root / folder / "config.json").read_text()) == {"made": "by another request"}


def test_an_interrupted_save_for_one_accounts_own_choice_is_finished_never_overwritten(apps, monkeypatch):
    save_account("Target Receipts", "primary", "brave")
    real = app_module._write_config

    def crash(cfg_path, key, v, *a, **k):
        if str(cfg_path).startswith(str(apps["Target Receipts"])):
            raise _Crash()
        return real(cfg_path, key, v, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", crash)
    with pytest.raises(_Crash):
        save_account("Target Receipts", "primary", "edge")
    monkeypatch.setattr(app_module, "_write_config", real)
    mark = app_module._browser_marks()[("Target Receipts", "primary")]
    assert mark["by"] == "account" and mark["to"] == "edge" and mark["own"] is True
    got = app_module.api_browser(app="Target Receipts", account="primary")
    assert got["account"]["unsettled"] and got["account"]["follows"] is False
    save("opera")
    # The explicit choice wins, and the global save did not rewrite it.
    assert browser_of(apps["Target Receipts"]) == "edge"
    assert ("Target Receipts", "primary") in app_module._browser_own()
    assert ("Target Receipts", "primary") not in app_module._browser_unsettled()


def test_a_hand_edited_account_whose_own_save_was_interrupted_keeps_the_choice_made(apps, monkeypatch):
    app_module._write_settings({app_module.BROWSER_KEY: "chrome"})
    (apps["Target Receipts"] / "config.json").write_text(
        json.dumps({"output_dir": ".", "browser": "brave"}), encoding="utf-8")
    real = app_module._write_config

    def crash(cfg_path, key, v, *a, **k):
        if str(cfg_path).startswith(str(apps["Target Receipts"])):
            raise _Crash()
        return real(cfg_path, key, v, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", crash)
    with pytest.raises(_Crash):
        save_account("Target Receipts", "primary", "edge")
    monkeypatch.setattr(app_module, "_write_config", real)
    save("opera")
    assert browser_of(apps["Target Receipts"]) == "edge"
    assert ("Target Receipts", "primary") in app_module._browser_own()
    save("vivaldi")
    assert browser_of(apps["Target Receipts"]) == "edge"


def test_a_follower_unreadable_during_a_save_is_written_as_a_follower_once_readable(apps):
    _follow(apps)
    cfg = apps["Target Receipts"] / "config.json"
    good = cfg.read_text()
    cfg.write_text("[1]", encoding="utf-8")
    got = save("edge")
    assert len(got["unreadable"]) == 1
    mark = app_module._browser_marks()[("Target Receipts", "primary")]
    assert mark["by"] == "global" and mark["to"] == "edge"
    cfg.write_text(good, encoding="utf-8")        # still on Chrome
    assert ("Target Receipts", "primary") not in app_module._browser_own()
    save("opera")
    assert browser_of(apps["Target Receipts"]) == "opera"
    assert ("Target Receipts", "primary") not in app_module._browser_own()
    assert app_module.BROWSER_UNSETTLED_KEY not in app_module._read_settings()


def test_the_older_list_of_unsettled_accounts_is_read_as_followers(apps):
    _follow(apps, "edge")
    data = app_module._read_settings()
    data[app_module.BROWSER_UNSETTLED_KEY] = [["Target Receipts", "primary"]]
    app_module._write_settings(data)
    marks = app_module._browser_marks()
    assert marks == {("Target Receipts", "primary"):
                     {"by": "global", "to": None, "own": False, "follow": False,
                      "from": None, "unknown": False}}
    assert app_module.api_browser()["unsettled"][0]["app"] == "Target Receipts"
    save("opera")
    assert browser_of(apps["Target Receipts"]) == "opera"
    assert ("Target Receipts", "primary") not in app_module._browser_own()
    assert app_module.BROWSER_UNSETTLED_KEY not in app_module._read_settings()


def test_a_second_install_of_a_provider_is_whole_when_the_first_fails_its_browser(apps, monkeypatch, tmp_path):
    import threading
    gate, inside = threading.Event(), threading.Event()
    real = app_module._browser_for_new
    calls = []

    def held(config):
        calls.append(1)
        if len(calls) == 1:
            inside.set()
            assert gate.wait(10)
            return False
        return real(config)

    monkeypatch.setattr(app_module, "_browser_for_new", held)
    root = tmp_path / "installs"
    root.mkdir()
    out = {}

    def first():
        try:
            app_module.create_install(root, "ezpassva")
        except HTTPException as e:
            out["first"] = e.status_code

    def second():
        out["second"] = app_module.create_install(root, "ezpassva")

    a = threading.Thread(target=first)
    a.start()
    assert inside.wait(10)
    b = threading.Thread(target=second)
    b.start()
    b.join(0.5)
    assert b.is_alive(), "the second install waits for the first"
    gate.set()
    a.join(10)
    b.join(10)
    assert out["first"] == 500 and out["second"] == "created"
    made = root / next(p["folder"] for p in app_module.list_providers() if p["slug"] == "ezpassva")
    assert (made / "config.json").is_file() and any(made.rglob("*.py"))
    assert len(list(made.rglob("*.py"))) >= 1


def test_a_global_save_keeps_the_mark_of_an_account_it_could_not_read(apps, monkeypatch):
    _follow(apps)
    real = app_module._write_settings

    def write(data):
        if data.get(app_module.BROWSER_KEY) == "edge":
            raise _Crash()
        real(data)

    monkeypatch.setattr(app_module, "_write_settings", write)
    with pytest.raises(_Crash):
        save("edge")
    monkeypatch.setattr(app_module, "_write_settings", real)
    cfg = apps["Target Receipts"] / "config.json"
    good = cfg.read_text()
    cfg.write_text("[1]", encoding="utf-8")
    got = save("opera")
    assert len(got["unreadable"]) == 1
    assert ("Target Receipts", "primary") in app_module._browser_unsettled()
    cfg.write_text(good, encoding="utf-8")
    assert [o["app"] for o in app_module.api_browser()["own"]] == ["Amex Statements"]
    save("opera")
    assert browser_of(apps["Target Receipts"]) == "opera"
    assert app_module.BROWSER_UNSETTLED_KEY not in app_module._read_settings()


def test_a_settings_file_that_is_not_text_is_never_written_over(apps):
    path = app_module._settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"a": "\xff\xfe"}')
    with pytest.raises(OSError):
        app_module._update_settings(lambda d: d.__setitem__("update_check", True))
    assert path.read_bytes() == b'{"a": "\xff\xfe"}'


def test_a_hand_edited_account_unreadable_during_a_save_is_never_taken_for_a_follower(apps):
    app_module._write_settings({app_module.BROWSER_KEY: "chrome"})
    cfg = apps["Target Receipts"] / "config.json"
    cfg.write_text(json.dumps({"output_dir": ".", "browser": "brave"}), encoding="utf-8")
    hand = cfg.read_text()
    cfg.write_text("[1]", encoding="utf-8")
    save("edge")
    mark = app_module._browser_marks()[("Target Receipts", "primary")]
    assert mark["unknown"] is True and mark["from"] == "chrome" and mark["to"] == "edge"
    cfg.write_text(hand, encoding="utf-8")
    got = save("opera")
    assert browser_of(apps["Target Receipts"]) == "brave"
    assert ("Target Receipts", "primary") in app_module._browser_own()
    assert ("Target Receipts", "primary") not in app_module._browser_unsettled()
    assert got["written"] >= 0
    save("vivaldi")
    assert browser_of(apps["Target Receipts"]) == "brave"


def test_a_follower_unreadable_during_a_save_holding_what_settings_held_is_written(apps):
    app_module._write_settings({app_module.BROWSER_KEY: "chrome"})
    cfg = apps["Target Receipts"] / "config.json"
    cfg.write_text(json.dumps({"output_dir": ".", "browser": "chrome"}), encoding="utf-8")
    good = cfg.read_text()
    cfg.write_text("[1]", encoding="utf-8")
    save("edge")
    cfg.write_text(good, encoding="utf-8")
    save("opera")
    assert browser_of(apps["Target Receipts"]) == "opera"
    assert ("Target Receipts", "primary") not in app_module._browser_own()


def test_every_follower_mark_keeps_the_browser_settings_held_before(apps, monkeypatch):
    _follow(apps)
    real = app_module._write_settings

    def write(data):
        if data.get(app_module.BROWSER_KEY) == "edge":
            raise _Crash()
        real(data)

    monkeypatch.setattr(app_module, "_write_settings", write)
    with pytest.raises(_Crash):
        save("edge")
    assert {m["from"] for m in app_module._browser_marks().values()} == {"chrome"}


def test_a_provider_installed_into_a_new_folder_ends_on_the_browser_chosen_meanwhile(apps, monkeypatch, tmp_path):
    import threading
    _follow(apps)
    gate, inside = threading.Event(), threading.Event()

    def stopped():
        inside.set()
        assert gate.wait(10)

    monkeypatch.setattr(app_module, "_installs_made", stopped)
    root = tmp_path / "newfolder"
    root.mkdir()
    t = threading.Thread(target=lambda: app_module._create_each(root, ["ezpassva"], {}, "", True))
    t.start()
    assert inside.wait(10)
    save("edge")                      # looks at the folder the panel has, not the new one
    gate.set()
    t.join(10)
    made = root / next(p["folder"] for p in app_module.list_providers() if p["slug"] == "ezpassva")
    assert browser_of(made) == "edge"
    assert app_module._read_settings()["apps_root"] == str(root.resolve())


def test_the_save_says_what_each_account_now_holds(apps, monkeypatch):
    save_account("Target Receipts", "primary", "brave")
    real = app_module._write_config

    def crash(cfg_path, key, v, *a, **k):
        if str(cfg_path).startswith(str(apps["Target Receipts"])):
            raise _Crash()
        return real(cfg_path, key, v, *a, **k)

    monkeypatch.setattr(app_module, "_write_config", crash)
    with pytest.raises(_Crash):
        save_account("Target Receipts", "primary", "edge")
    monkeypatch.setattr(app_module, "_write_config", real)
    got = save("opera")
    mine = [r for r in got["results"] if r["provider"] == "Target"]
    assert mine == [{"account": mine[0]["account"], "provider": "Target", "browser": "edge"}]
    assert "results" in (Path(__file__).resolve().parents[1] / "static" / "app.js").read_text(encoding="utf-8")


def _interrupted_after_the_config(apps, monkeypatch):
    save_account("Target Receipts", "primary", "chrome")
    real = app_module._browser_update

    def update(**k):
        if k.get("unsettled_drop") == [("Target Receipts", "primary")] and "own_add" in k:
            raise _Crash()
        return real(**k)

    monkeypatch.setattr(app_module, "_browser_update", update)
    with pytest.raises(_Crash):
        save_account("Target Receipts", "primary", "edge")
    monkeypatch.setattr(app_module, "_browser_update", real)
    from paperpull_core import browser
    monkeypatch.setattr(browser, "debug_port_holder", lambda port, timeout=1.5: "chrome")


def test_a_retried_account_save_that_only_clears_the_mark_still_warns(apps, monkeypatch):
    _interrupted_after_the_config(apps, monkeypatch)
    assert browser_of(apps["Target Receipts"]) == "edge"
    got = save_account("Target Receipts", "primary", "edge")
    assert got["written"] is False and len(got["close_first"]) == 1


def test_a_global_save_that_finishes_an_account_mark_without_writing_still_warns(apps, monkeypatch):
    _interrupted_after_the_config(apps, monkeypatch)
    got = save("opera")
    assert any("Target" in t for t in got["close_first"])
    assert browser_of(apps["Target Receipts"]) == "edge"


def test_an_install_leaves_alone_what_a_save_changed_before_its_last_pass(apps, monkeypatch, tmp_path):
    import threading
    _follow(apps)
    root = tmp_path / "installs"
    root.mkdir()
    _move_to(root)      # the panel is on the folder the install is made in
    folder = next(p["folder"] for p in app_module.list_providers() if p["slug"] == "ezpassva")
    live = dict(app_module.discover_apps())

    def discover():
        out = dict(live)
        d = root / folder
        if (d / "config.json").is_file():
            out[folder] = {"name": folder, "dir": str(d), "accounts": app_module._accounts(d)}
        return out

    monkeypatch.setattr(app_module, "discover_apps", discover)
    gate, inside = threading.Event(), threading.Event()

    def stopped():
        inside.set()
        assert gate.wait(10)

    monkeypatch.setattr(app_module, "_installs_made", stopped)
    t = threading.Thread(target=lambda: app_module._create_each(root, ["ezpassva"], {}, "", True))
    t.start()
    assert inside.wait(10)
    # The new config is visible and holds Chrome, and a tab gives it a choice of its own.
    # It is chosen as the browser it already holds, and Settings then moves on.
    save_account(folder, "primary", "chrome")
    save("edge")
    gate.set()
    t.join(10)
    assert browser_of(root / folder) == "chrome"
    assert (folder, "primary") in app_module._browser_own()


def test_a_rollback_puts_back_a_value_that_was_not_a_string_and_a_key_that_was_not_there(apps, monkeypatch):
    chase = apps["Chase Statements"]
    cfg = json.loads((chase / "config.json").read_text())
    cfg["browser"] = False
    (chase / "config.json").write_text(json.dumps(cfg))
    app_module._browser_update(unsettled_add={
        ("Chase Statements", "primary"): app_module._mark("account", "chrome")})
    _break(monkeypatch, apps["Target Receipts"], value="opera")
    with pytest.raises(HTTPException):
        save("opera")
    after = json.loads((chase / "config.json").read_text())
    assert after["browser"] is False
    assert "browser" not in json.loads((chase / "config.spouse.json").read_text())


def test_an_install_whose_browser_cannot_be_saved_says_what_is_left_of_its_folder(apps, monkeypatch, tmp_path):
    monkeypatch.setattr(app_module, "_browser_for_new", lambda config: False)
    root = tmp_path / "installs"
    root.mkdir()
    with pytest.raises(HTTPException) as e:
        app_module.create_install(root, "ezpassva")
    assert "browser could not be saved" in e.value.detail and "Nothing was left" in e.value.detail
    monkeypatch.setattr(app_module.shutil, "rmtree", lambda *a, **k: None)
    with pytest.raises(HTTPException) as e:
        app_module.create_install(root, "ezpassva")
    assert "could not be taken away whole" in e.value.detail


def _move_to(folder):
    app_module._update_settings(lambda d: d.__setitem__("apps_root", str(folder)))


def test_the_marks_of_one_apps_folder_are_never_read_in_another(apps, tmp_path):
    _move_to(tmp_path / "one")
    mark = app_module._mark("account", "edge")
    app_module._browser_update(unsettled_add={("Target Receipts", "primary"): mark})
    assert app_module._browser_unsettled() == {("Target Receipts", "primary")}
    _move_to(tmp_path / "two")
    assert app_module._browser_unsettled() == set()
    assert app_module.api_browser("Target Receipts")["account"]["unsettled"] is False
    # A mark made there, and one dropped there, leave the other folder's as it was.
    app_module._browser_update(unsettled_add={("Target Receipts", "primary"): mark})
    app_module._browser_update(unsettled_drop=[("Target Receipts", "primary")])
    assert app_module._browser_unsettled() == set()
    _move_to(tmp_path / "one")
    assert app_module._browser_marks() == {("Target Receipts", "primary"): mark}


def test_a_mark_without_a_folder_as_0_76_0_saved_it_is_read_and_saved_with_one(apps, tmp_path):
    _move_to(tmp_path / "one")
    data = app_module._read_settings()
    data[app_module.BROWSER_UNSETTLED_KEY] = {
        "Target Receipts\nprimary": {"by": "account", "to": "edge", "own": True, "follow": False}}
    app_module._write_settings(data)
    old = app_module._browser_marks()[("Target Receipts", "primary")]
    assert old["by"] == "account" and old["to"] == "edge" and old["own"] is True
    # Written again, it names the folder, and only that folder reads it.
    app_module._browser_update(unsettled_add={("Chase Statements", "primary"): app_module._mark("global", "edge")})
    keys = list(app_module._read_settings()[app_module.BROWSER_UNSETTLED_KEY])
    assert all(len(k.split("\n")) == 3 for k in keys) and len(keys) == 2
    assert set(app_module._browser_marks()) == {("Target Receipts", "primary"),
                                                ("Chase Statements", "primary")}
    _move_to(tmp_path / "two")
    assert app_module._browser_marks() == {}


def test_an_install_retried_after_its_folder_could_not_be_saved_gets_the_browser_chosen_meanwhile(apps, monkeypatch, tmp_path):
    _follow(apps)
    root = tmp_path / "newfolder"
    root.mkdir()
    folder = next(p["folder"] for p in app_module.list_providers() if p["slug"] == "ezpassva")
    real = app_module._update_settings
    monkeypatch.setattr(app_module, "_update_settings",
                        lambda change: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(HTTPException):
        app_module._create_each(root, ["ezpassva"], {}, "", True)
    monkeypatch.setattr(app_module, "_update_settings", real)
    stale = browser_of(root / folder)
    save("edge")                      # looks at the folder the panel is on, not the new one
    assert browser_of(root / folder) == stale != "edge"
    created, existed = app_module._create_each(root, ["ezpassva"], {}, "", True)
    assert existed == ["ezpassva"]
    assert browser_of(root / folder) == "edge"


def test_a_retried_install_leaves_alone_a_config_that_was_changed_since(apps, monkeypatch, tmp_path):
    _follow(apps)
    root = tmp_path / "newfolder"
    root.mkdir()
    folder = next(p["folder"] for p in app_module.list_providers() if p["slug"] == "ezpassva")
    real = app_module._update_settings
    monkeypatch.setattr(app_module, "_update_settings",
                        lambda change: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(HTTPException):
        app_module._create_each(root, ["ezpassva"], {}, "", True)
    monkeypatch.setattr(app_module, "_update_settings", real)
    cfg = root / folder / "config.json"
    data = json.loads(cfg.read_text())
    data["browser"] = "brave"
    cfg.write_text(json.dumps(data))
    save("edge")
    app_module._create_each(root, ["ezpassva"], {}, "", True)
    assert browser_of(root / folder) == "brave"
    # Published, so a third try no longer treats it as one made and unpublished.
    assert str(cfg) not in app_module._UNPUBLISHED


def test_a_country_store_install_retried_after_its_folder_could_not_be_saved_gets_the_browser_chosen_meanwhile(apps, monkeypatch, tmp_path):
    _follow(apps)
    root = tmp_path / "newfolder"
    root.mkdir()
    real = app_module._update_settings
    monkeypatch.setattr(app_module, "_update_settings",
                        lambda change: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(HTTPException):
        app_module._create_each(root, ["amazon"], {"amazon": "amazon.ca"}, "", True)
    monkeypatch.setattr(app_module, "_update_settings", real)
    made = [d for d in root.iterdir() if (d / "config.json").is_file()]
    assert len(made) == 1
    save("edge")
    assert browser_of(made[0]) != "edge"
    created, existed = app_module._create_each(root, ["amazon"], {"amazon": "amazon.ca"}, "", True)
    assert existed == ["amazon"]
    assert browser_of(made[0]) == "edge"


def test_marks_of_0_76_0_stay_with_the_folder_that_was_current_when_first_read(apps, tmp_path):
    _move_to(tmp_path / "one")
    data = app_module._read_settings()
    data[app_module.BROWSER_UNSETTLED_KEY] = {
        "Target Receipts\nprimary": {"by": "global", "to": None, "own": False, "follow": False}}
    app_module._write_settings(data)
    assert ("Target Receipts", "primary") in app_module._browser_marks()
    # Saved with the folder at once, so no write is needed for it to stay put.
    assert all(len(k.split("\n")) == 3 for k in app_module._read_settings()[app_module.BROWSER_UNSETTLED_KEY])
    _move_to(tmp_path / "two")
    assert app_module._browser_marks() == {}
    assert app_module.api_browser("Target Receipts")["account"]["unsettled"] is False
    _move_to(tmp_path / "one")
    assert ("Target Receipts", "primary") in app_module._browser_marks()


def test_a_save_writes_its_marks_under_the_folder_it_began_in(apps, monkeypatch, tmp_path):
    _follow(apps)
    _move_to(tmp_path / "one")
    one = app_module._marks_root()
    real = app_module._browser_update
    seen = []

    def update(**k):
        if "unsettled_add" in k and not seen:
            seen.append(1)
            _move_to(tmp_path / "two")        # the panel is moved mid-save
        return real(**k)

    monkeypatch.setattr(app_module, "_browser_update", update)
    save("edge")
    assert seen
    _move_to(tmp_path / "one")
    assert one == app_module._marks_root()
    # The recovery marks went under the folder the save began in, and were
    # cleared there, none left under the folder moved to.
    keys = list(app_module._read_settings().get(app_module.BROWSER_UNSETTLED_KEY, {}))
    assert all(k.endswith("\n" + one) for k in keys)
    _move_to(tmp_path / "two")
    assert app_module._browser_marks() == {}


def test_an_account_save_writes_its_mark_under_the_folder_it_began_in(apps, monkeypatch, tmp_path):
    _move_to(tmp_path / "one")
    one = app_module._marks_root()
    real = app_module._browser_update
    seen = []

    def update(**k):
        if "unsettled_add" in k and not seen:
            seen.append(1)
            _move_to(tmp_path / "two")
        return real(**k)

    monkeypatch.setattr(app_module, "_browser_update", update)

    def crash(*a, **k):
        raise _Crash()

    monkeypatch.setattr(app_module, "_write_config", crash)
    with pytest.raises(_Crash):
        save_account("Target Receipts", "primary", "edge")
    assert seen
    keys = list(app_module._read_settings()[app_module.BROWSER_UNSETTLED_KEY])
    assert keys and all(k.endswith("\n" + one) for k in keys)


def _switch(folder):
    return asyncio.run(app_module.api_root_set(_Req({"root": str(folder)})))


def _a_switch_asked_during(apps, monkeypatch, tmp_path, run):
    """Starts `run` with the first look at the apps held open, asks for a
    switch of folder meanwhile, and returns what each _browser_update saw as
    (the folder it was given, the folder the settings held)."""
    import threading
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    _move_to(one)
    here = app_module._marks_root()
    real_discover, real_update = app_module.discover_apps, app_module._browser_update
    gate, inside = threading.Event(), threading.Event()
    state, seen = {"held": False}, []

    def discover():
        if not state["held"]:
            state["held"] = True
            inside.set()
            assert gate.wait(10)
        return real_discover()

    def update(**k):
        seen.append((k.get("root"), app_module._read_settings().get("apps_root")))
        return real_update(**k)

    monkeypatch.setattr(app_module, "discover_apps", discover)
    monkeypatch.setattr(app_module, "_browser_update", update)
    saver = threading.Thread(target=run)
    saver.start()
    assert inside.wait(10)
    switcher = threading.Thread(target=lambda: _switch(two))
    switcher.start()
    switcher.join(0.7)
    waited = switcher.is_alive() and app_module._read_settings()["apps_root"] == str(one.resolve())
    gate.set()
    saver.join(10)
    switcher.join(10)
    assert waited, "the switch did not wait for the save"
    assert app_module._read_settings()["apps_root"] == str(two.resolve())
    return here, seen


def test_a_switch_of_folder_asked_during_a_global_save_waits_for_it(apps, monkeypatch, tmp_path):
    _follow(apps)
    here, seen = _a_switch_asked_during(apps, monkeypatch, tmp_path, lambda: save("edge"))
    assert seen and {r for r, _ in seen} == {here}
    assert {a for _, a in seen} == {str((tmp_path / "one").resolve())}


def test_a_switch_of_folder_asked_during_an_account_save_waits_for_it(apps, monkeypatch, tmp_path):
    here, seen = _a_switch_asked_during(
        apps, monkeypatch, tmp_path, lambda: save_account("Target Receipts", "primary", "edge"))
    assert seen and {r for r, _ in seen} == {here}
    assert {a for _, a in seen} == {str((tmp_path / "one").resolve())}


def test_marks_of_0_76_0_stay_with_the_folder_left_when_it_is_switched_before_any_read(apps, tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    _move_to(one)
    here = app_module._marks_root()
    data = app_module._read_settings()
    data[app_module.BROWSER_UNSETTLED_KEY] = {
        "Target Receipts\nprimary": {"by": "global", "to": None, "own": False, "follow": False}}
    app_module._write_settings(data)
    _switch(two)
    assert app_module._browser_marks() == {}
    assert ("Target Receipts", "primary") in app_module._browser_marks(root=here)


def test_a_switch_whose_old_marks_cannot_be_tagged_is_refused(apps, monkeypatch, tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    _move_to(one)
    data = app_module._read_settings()
    data[app_module.BROWSER_UNSETTLED_KEY] = {"Target Receipts\nprimary": {"by": "global"}}
    app_module._write_settings(data)
    real = app_module._update_settings
    calls = []

    def update(change):
        # Only the write that tags the marks fails. The folder's own would not.
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk")
        return real(change)

    monkeypatch.setattr(app_module, "_update_settings", update)
    with pytest.raises(HTTPException) as e:
        _switch(two)
    assert e.value.status_code == 500 and len(calls) == 1
    monkeypatch.setattr(app_module, "_update_settings", real)
    assert app_module._read_settings()["apps_root"] == str(one.resolve())
    assert "Target Receipts\nprimary" in app_module._read_settings()[app_module.BROWSER_UNSETTLED_KEY]


def test_an_install_retried_through_a_link_to_its_folder_is_still_handed_off(apps, monkeypatch, tmp_path):
    _follow(apps)
    root = tmp_path / "newfolder"
    root.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(root, target_is_directory=True)
    except OSError:
        pytest.skip("no links here")
    folder = next(p["folder"] for p in app_module.list_providers() if p["slug"] == "ezpassva")
    real = app_module._update_settings
    monkeypatch.setattr(app_module, "_update_settings",
                        lambda change: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(HTTPException):
        app_module._create_each(root, ["ezpassva"], {}, "", True)
    monkeypatch.setattr(app_module, "_update_settings", real)
    save("edge")
    app_module._create_each(link, ["ezpassva"], {}, "", True)
    assert browser_of(root / folder) == "edge"


def test_a_choice_of_its_own_in_one_folder_does_not_block_a_country_store_retry_in_another(apps, monkeypatch, tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    _follow(apps)
    _move_to(one)
    real = app_module._update_settings
    monkeypatch.setattr(app_module, "_update_settings",
                        lambda change: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(HTTPException):
        app_module._create_each(two, ["amazon"], {"amazon": "amazon.ca"}, "", True)
    monkeypatch.setattr(app_module, "_update_settings", real)
    made = [d for d in two.iterdir() if (d / "config.json").is_file()]
    assert len(made) == 1
    # The same app and account, in the folder the panel is on, has a browser of its own.
    app_module._browser_update(own_add=[(made[0].name, "primary")])
    save("edge")
    app_module._create_each(two, ["amazon"], {"amazon": "amazon.ca"}, "", True)
    assert browser_of(made[0]) == "edge"
    assert (made[0].name, "primary") in app_module._browser_own(root=app_module._marks_root(one))


def test_the_pairs_of_own_choices_0_76_0_saved_stay_with_the_folder_left(apps, tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    _move_to(one)
    here = app_module._marks_root()
    data = app_module._read_settings()
    data[app_module.BROWSER_OWN_KEY] = [["Target Receipts", "primary"]]
    app_module._write_settings(data)
    _switch(two)
    assert app_module._browser_own() == set()
    assert app_module._browser_own(root=here) == {("Target Receipts", "primary")}


def test_a_switch_whose_old_own_choices_cannot_be_tagged_is_refused(apps, monkeypatch, tmp_path):
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    _move_to(one)
    data = app_module._read_settings()
    data[app_module.BROWSER_OWN_KEY] = [["Target Receipts", "primary"]]
    app_module._write_settings(data)
    real = app_module._update_settings
    calls = []

    def update(change):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk")
        return real(change)

    monkeypatch.setattr(app_module, "_update_settings", update)
    with pytest.raises(HTTPException):
        _switch(two)
    monkeypatch.setattr(app_module, "_update_settings", real)
    assert app_module._read_settings()["apps_root"] == str(one.resolve())
    assert app_module._read_settings()[app_module.BROWSER_OWN_KEY] == [["Target Receipts", "primary"]]


def _a_sample_toggle_asked_during(apps, monkeypatch, tmp_path, run):
    import threading
    one = tmp_path / "one"
    one.mkdir()
    _move_to(one)
    here = app_module._marks_root()
    sample = tmp_path / "sample"
    sample.mkdir()
    monkeypatch.setattr(app_module, "_open_sample", lambda: sample)
    real_discover, real_update = app_module.discover_apps, app_module._browser_update
    gate, inside = threading.Event(), threading.Event()
    state, seen = {"held": False}, []

    def discover():
        if not state["held"]:
            state["held"] = True
            inside.set()
            assert gate.wait(10)
        return real_discover()

    def update(**k):
        seen.append((k.get("root"), app_module._SAMPLE))
        return real_update(**k)

    monkeypatch.setattr(app_module, "discover_apps", discover)
    monkeypatch.setattr(app_module, "_browser_update", update)
    monkeypatch.setattr(app_module, "_SAMPLE", None)
    saver = threading.Thread(target=run)
    saver.start()
    assert inside.wait(10)
    toggler = threading.Thread(target=lambda: asyncio.run(
        app_module.api_sample(_Req({"on": True}))))
    toggler.start()
    toggler.join(0.7)
    waited = toggler.is_alive() and app_module._SAMPLE is None
    gate.set()
    saver.join(10)
    toggler.join(10)
    assert waited, "the sample toggle did not wait for the save"
    assert app_module._SAMPLE == sample
    return here, seen


def test_a_sample_toggle_asked_during_a_global_save_waits_for_it(apps, monkeypatch, tmp_path):
    _follow(apps)
    here, seen = _a_sample_toggle_asked_during(apps, monkeypatch, tmp_path, lambda: save("edge"))
    assert seen and {r for r, _ in seen} == {here} and {s for _, s in seen} == {None}


def test_a_sample_toggle_asked_during_an_account_save_waits_for_it(apps, monkeypatch, tmp_path):
    here, seen = _a_sample_toggle_asked_during(
        apps, monkeypatch, tmp_path, lambda: save_account("Target Receipts", "primary", "edge"))
    assert seen and {r for r, _ in seen} == {here} and {s for _, s in seen} == {None}


def test_an_unpublished_config_is_known_by_the_file_not_its_spelling(apps, tmp_path):
    cfg = tmp_path / "config.json"
    cfg.write_text("{}")
    alias = tmp_path / "Config-Alias.json"
    try:
        import os
        os.link(cfg, alias)
    except OSError:
        pytest.skip("no hard links here")
    assert app_module._config_key(cfg) == app_module._config_key(alias)
    assert app_module._config_key(cfg) != app_module._config_key(tmp_path / "other.json")


def _a_save_refused_once_the_sample_took_the_lock_first(apps, monkeypatch, tmp_path, run):
    import threading
    before = (app_module._read_settings(), {n: browser_of(d) for n, d in apps.items()})
    caught = []

    def go():
        try:
            run()
        except HTTPException as e:
            caught.append(e)

    app_module._BROWSER_SETTINGS.acquire()          # what a sample toggle holds
    try:
        t = threading.Thread(target=go)
        t.start()
        t.join(0.5)
        assert t.is_alive(), "the save did not wait for the lock"
        monkeypatch.setattr(app_module, "_SAMPLE", tmp_path)   # the toggle turns it on
    finally:
        app_module._BROWSER_SETTINGS.release()
    t.join(10)
    assert len(caught) == 1 and caught[0].status_code == 409 and "sample" in caught[0].detail
    assert (app_module._read_settings(), {n: browser_of(d) for n, d in apps.items()}) == before


def test_a_global_save_waiting_for_the_sample_toggle_is_refused_and_writes_nothing(apps, monkeypatch, tmp_path):
    _follow(apps)
    _a_save_refused_once_the_sample_took_the_lock_first(
        apps, monkeypatch, tmp_path, lambda: app_module._save_browser("edge"))


def test_an_account_save_waiting_for_the_sample_toggle_is_refused_and_writes_nothing(apps, monkeypatch, tmp_path):
    _a_save_refused_once_the_sample_took_the_lock_first(
        apps, monkeypatch, tmp_path,
        lambda: app_module._save_account_browser(
            {"app": "Target Receipts", "account": "primary", "browser": "edge"}))


def _failed_folder_save(monkeypatch, root, slugs, stores=None):
    real = app_module._update_settings
    monkeypatch.setattr(app_module, "_update_settings",
                        lambda change: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(HTTPException):
        app_module._create_each(root, slugs, stores or {}, "", True)
    monkeypatch.setattr(app_module, "_update_settings", real)


def test_a_config_that_cannot_be_read_in_the_publishing_pass_is_kept_for_the_next_try(apps, monkeypatch, tmp_path):
    _follow(apps)
    root = tmp_path / "newfolder"
    root.mkdir()
    folder = next(p["folder"] for p in app_module.list_providers() if p["slug"] == "ezpassva")
    _failed_folder_save(monkeypatch, root, ["ezpassva"])
    cfg = root / folder / "config.json"
    good = cfg.read_text()
    cfg.write_text("{ not json")
    save("edge")
    with pytest.raises(HTTPException) as e:
        app_module._create_each(root, ["ezpassva"], {}, "", True)
    assert "could not be read" in e.value.detail
    assert cfg.read_text() == "{ not json"
    cfg.write_text(good)
    app_module._create_each(root, ["ezpassva"], {}, "", True)
    assert browser_of(root / folder) == "edge"


def test_a_retry_knows_what_an_earlier_pass_wrote_when_a_later_config_failed(apps, monkeypatch, tmp_path):
    _follow(apps)
    root = tmp_path / "newfolder"
    root.mkdir()
    slugs = ["ezpassva", "amazon"]
    stores = {"amazon": "amazon.ca"}
    _failed_folder_save(monkeypatch, root, slugs, stores)
    # The first pass writes one config, "edge" now being the choice, and fails on the next.
    app_module._update_settings(lambda d: d.__setitem__(app_module.BROWSER_KEY, "edge"))
    real = app_module._browser_for_new
    calls = []

    def flaky(config):
        calls.append(config)
        return real(config) if len(calls) == 1 else False

    monkeypatch.setattr(app_module, "_browser_for_new", flaky)
    with pytest.raises(HTTPException):
        app_module._create_each(root, slugs, stores, "", True)
    monkeypatch.setattr(app_module, "_browser_for_new", real)
    assert browser_of(calls[0].parent) == "edge"
    app_module._update_settings(lambda d: d.__setitem__(app_module.BROWSER_KEY, "opera"))
    app_module._create_each(root, slugs, stores, "", True)
    configs = [d for d in root.iterdir() if (d / "config.json").is_file()]
    assert len(configs) == 2 and {browser_of(d) for d in configs} == {"opera"}
