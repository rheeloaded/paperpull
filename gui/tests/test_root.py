"""Where the control panel looks for the downloaders.

An installed copy has no apps/ beside it, so the folder has to come from
somewhere else, and it has to survive an upgrade that replaces the program.
These pin down the order of precedence, what is remembered, and what the page
is allowed to set.

The endpoints are called directly rather than through a test client, so the
GUI's test suite needs nothing beyond what the GUI itself already needs.
"""
import asyncio
import inspect
import json
import os
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
fastapi = pytest.importorskip("fastapi")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """A private settings file, so tests never touch the real one."""
    p = tmp_path / "settings" / "settings.json"
    monkeypatch.setattr(app_module, "_settings_path", lambda: p)
    monkeypatch.delenv("APPS_ROOT", raising=False)
    return p


def _installs(root: Path, n: int):
    """n folders that look like apps, because they hold an entry script."""
    for i in range(n):
        d = root / ("App %d" % i)
        d.mkdir(parents=True)
        (d / ("app%d_docs.py" % i)).write_text("", encoding="utf-8")
    return root


class _Req:
    def __init__(self, body):
        self._body = body

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


def _post(body):
    return asyncio.run(app_module.api_root_set(_Req(body)))


# -- precedence --------------------------------------------------------------

def test_the_default_is_the_repo_layout(settings):
    assert app_module.apps_root() == app_module._DEFAULT_ROOT
    assert app_module.root_source() == "default"


def test_a_saved_choice_beats_the_default(settings, tmp_path):
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"apps_root": str(tmp_path)}), encoding="utf-8")
    assert app_module.apps_root() == tmp_path
    assert app_module.root_source() == "settings"


def test_the_contributor_panel_leaves_an_existing_install_alone(tmp_path, monkeypatch):
    installed = _installs(tmp_path / "installed", 1)
    script = installed / "App 0" / "app0_docs.py"
    script.write_text("# local edit", encoding="utf-8")
    app_module._write_settings({"apps_root": str(installed)})
    settings = app_module._settings_path()
    original = settings.read_bytes()
    templates = _installs(tmp_path / "templates", 1)
    monkeypatch.setattr(app_module, "_templates_root", lambda: templates)

    private = tmp_path / "contributor"
    monkeypatch.setenv("PAPERPULL_CONTRIB_DIR", str(private))
    first = app_module.api_apps()
    assert script.read_text(encoding="utf-8") == "# local edit"
    assert first["apps"] == first["refreshed"] == {}
    assert not app_module._read_settings()
    suggested = Path(app_module.api_providers()["suggested_root"])
    assert suggested == Path(first["apps_root"]) == private / "apps"
    suggested.mkdir(parents=True)
    created, _ = app_module._create_each(suggested, ["App 0"], {}, "", publish=True)
    assert created == ["App 0"]
    assert app_module._settings_path() == private / "settings.json"
    assert Path(app_module._read_settings()["apps_root"]) == suggested.resolve()
    assert settings.read_bytes() == original
    assert script.read_text(encoding="utf-8") == "# local edit"


def test_the_environment_beats_a_saved_choice(settings, tmp_path, monkeypatch):
    """The override exists for running from the repo, and it must win, or
    setting it would silently do nothing on a machine with a saved choice."""
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"apps_root": str(tmp_path / "saved")}), encoding="utf-8")
    monkeypatch.setenv("APPS_ROOT", str(tmp_path / "env"))
    assert app_module.apps_root() == tmp_path / "env"
    assert app_module.root_source() == "environment"


def test_a_corrupt_settings_file_falls_back_rather_than_crashing(settings):
    settings.parent.mkdir(parents=True)
    settings.write_text("{ not json", encoding="utf-8")
    assert app_module.apps_root() == app_module._DEFAULT_ROOT


def test_settings_live_outside_the_install_folder(tmp_path, monkeypatch):
    """So an upgrade that replaces the program keeps the choice.

    This asks the real _settings_path, which on Windows looks for the file
    in Roaming AppData and moves one across from Local AppData. So every
    folder it reads is pointed inside this test's temp folder first. Left
    with the real folders it looked at the developer's own Roaming AppData
    on every run, and on a machine that still had only the old Local AppData
    file it moved that file."""
    home = tmp_path / "home"
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    # Path.home() reads USERPROFILE on Windows and HOME everywhere else
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for platform in ("win32", "darwin", "linux"):
        monkeypatch.setattr(app_module.sys, "platform", platform)
        p = app_module._settings_path()
        assert app_module.HERE not in p.parents, (platform, p)
        assert p.name == "settings.json"


def test_the_install_folder_check_leaves_the_machines_settings_alone(tmp_path, monkeypatch):
    """test_settings_live_outside_the_install_folder asks the real
    _settings_path. Here it runs on a stand-in machine that still has only
    the old Local AppData file. It must leave that file where it is and take
    every answer from folders of its own. Before its folders were pointed at
    its own temp folder it moved this file into Roaming AppData, and passed."""
    machine = tmp_path / "machine"
    for name, folder in (("APPDATA", "Roaming"), ("LOCALAPPDATA", "Local"),
                         ("XDG_CONFIG_HOME", "config"), ("HOME", "home"),
                         ("USERPROFILE", "home")):
        monkeypatch.setenv(name, str(machine / folder))
    old = machine / "Local" / "PaperPull" / "settings.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"apps_root": "D:/mine"}', encoding="utf-8")
    real, answers = app_module._settings_path, []

    def answer():
        answers.append(real())
        return answers[-1]

    monkeypatch.setattr(app_module, "_settings_path", answer)
    own = tmp_path / "own"
    own.mkdir()
    check = test_settings_live_outside_the_install_folder
    with monkeypatch.context() as inner:
        # Only the fixtures it asks for, so a version that takes no tmp_path
        # still runs here and shows what it does.
        given = {"tmp_path": own, "monkeypatch": inner}
        check(**{k: given[k] for k in inspect.signature(check).parameters})

    left = sorted(p.relative_to(machine).as_posix() for p in machine.rglob("*"))
    assert left == ["Local", "Local/PaperPull", "Local/PaperPull/settings.json"], left
    assert old.read_text(encoding="utf-8") == '{"apps_root": "D:/mine"}'
    assert answers, "the check never asked where the settings live"
    assert not [p for p in answers if machine in p.parents], answers


# -- the page setting it ---------------------------------------------------

def test_a_real_folder_is_saved_and_counted(settings, tmp_path):
    root = _installs(tmp_path / "downloaders", 3)
    got = _post({"root": str(root)})
    assert got["apps"] == 3
    assert got["source"] == "settings"
    assert json.loads(settings.read_text(encoding="utf-8"))["apps_root"] == str(root.resolve())
    assert app_module.apps_root() == root.resolve()


def test_an_empty_folder_is_accepted_but_reported_as_empty(settings, tmp_path):
    """Pointing at a folder before moving the installs into it is a
    reasonable order of operations, so it is allowed and made obvious."""
    empty = tmp_path / "nothing-here"
    empty.mkdir()
    assert _post({"root": str(empty)})["apps"] == 0


def test_a_folder_that_does_not_exist_is_refused(settings, tmp_path):
    with pytest.raises(fastapi.HTTPException) as e:
        _post({"root": str(tmp_path / "missing")})
    assert e.value.status_code == 400
    assert not settings.exists(), "it was saved despite being refused"


def test_a_relative_path_is_refused(settings):
    with pytest.raises(fastapi.HTTPException) as e:
        _post({"root": "Documents/downloaders"})
    assert e.value.status_code == 400


def test_an_empty_path_is_refused(settings):
    with pytest.raises(fastapi.HTTPException) as e:
        _post({"root": "   "})
    assert e.value.status_code == 400


def test_a_body_that_is_not_json_is_refused(settings):
    with pytest.raises(fastapi.HTTPException) as e:
        _post(ValueError("bad body"))
    assert e.value.status_code == 400


def test_surrounding_quotes_are_tolerated(settings, tmp_path):
    """Windows Explorer's "Copy as path" wraps the path in quotes, and pasting
    that is exactly what somebody will do."""
    root = _installs(tmp_path / "downloaders", 1)
    got = _post({"root": '"%s"' % root})
    assert got["apps"] == 1


def test_the_page_cannot_override_the_environment(settings, tmp_path, monkeypatch):
    """When APPS_ROOT is set, a saved choice would be ignored anyway. Refusing
    is better than saving something that appears to do nothing."""
    monkeypatch.setenv("APPS_ROOT", str(tmp_path))
    with pytest.raises(fastapi.HTTPException) as e:
        _post({"root": str(tmp_path)})
    assert e.value.status_code == 409


def test_changing_the_folder_forgets_the_cached_status_module(settings, tmp_path):
    """The status report is looked for relative to the root, so a cached
    answer for the old root would be wrong for the new one."""
    _installs(tmp_path / "a", 1)
    app_module._STATUS_MOD = False
    _post({"root": str(tmp_path / "a")})
    assert app_module._STATUS_MOD is None


# -- what counts as an install ---------------------------------------------

def test_only_folders_with_an_entry_script_count(tmp_path):
    root = _installs(tmp_path, 2)
    (root / "Not An App").mkdir()
    (root / "Not An App" / "notes.txt").write_text("", encoding="utf-8")
    (root / "loose_file.py").write_text("", encoding="utf-8")
    assert app_module._looks_like_installs(root) == 2


def test_a_hidden_copy_beside_the_script_is_never_the_script(tmp_path):
    """A Mac leaves "._ally_docs.py" beside ally_docs.py on a network drive
    or a disk it did not format, and it sorts first, so the server's Login
    ran it and Python refused its null bytes (#76)."""
    app = tmp_path / "Ally Statements"
    app.mkdir()
    (app / "ally_docs.py").write_text("", encoding="utf-8")
    (app / "._ally_docs.py").write_bytes(b"\x00\x05\x16\x07\x00\x02\x00\x00Mac OS X")
    assert app_module._entry_script(app).name == "ally_docs.py"
    (app / "ally_docs.py").unlink()
    assert app_module._entry_script(app) is None


def test_a_missing_root_counts_as_zero(tmp_path):
    assert app_module._looks_like_installs(tmp_path / "nope") == 0


def test_the_packaged_app_never_defaults_inside_its_own_bundle(settings, monkeypatch):
    """On macOS the bundle sits under /Applications, where the system blocks
    writes, and on either platform an upgrade replaces it. The first-run
    screen offered ~/Documents/PaperPull while the header said the bundle."""
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    assert app_module.apps_root() == Path.home() / "Documents" / "PaperPull"
    assert app_module.root_source() == "default"


def test_a_packaged_install_is_not_told_to_run_setup(settings, tmp_path, monkeypatch):
    """No per-app venv is the normal state in the package, the bundled
    interpreter carries everything. The checkout-era hint about setup.bat
    showed on every app of a packaged install."""
    root = tmp_path / "installs"
    _installs(root, 1)
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"apps_root": str(root)}), encoding="utf-8")
    monkeypatch.setattr(app_module, "_is_packaged", lambda: False)
    monkeypatch.setattr(app_module, "_runs_apps", lambda: False)
    checkout = app_module.discover_apps()
    assert all(a["needs_setup"] for a in checkout.values())
    monkeypatch.setattr(app_module, "_runs_apps", lambda: True)
    assert not any(a["needs_setup"] for a in app_module.discover_apps().values()), \
        "a checkout whose panel setup-all has set up runs them on it"
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    packaged = app_module.discover_apps()
    assert not any(a["needs_setup"] for a in packaged.values())


def test_on_windows_settings_live_in_roaming_appdata_not_beside_the_program(tmp_path, monkeypatch):
    """The installer puts the program in Local AppData. The settings file sat
    in the same folder for two releases and survived only because nothing
    happened to delete it. A Store install makes that folder read-only."""
    monkeypatch.setattr(app_module.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    p = app_module._settings_path()
    assert p == tmp_path / "Roaming" / "PaperPull" / "settings.json"


def test_a_settings_file_from_an_earlier_version_is_moved_once(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    old = tmp_path / "Local" / "PaperPull" / "settings.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"apps_root": "D:/mine"}', encoding="utf-8")
    p = app_module._settings_path()
    assert p == tmp_path / "Roaming" / "PaperPull" / "settings.json"
    assert p.read_text(encoding="utf-8") == '{"apps_root": "D:/mine"}'
    assert not old.exists(), "the old copy must not linger to be read by mistake"
    # the program folder beside it is untouched
    assert (tmp_path / "Local" / "PaperPull").is_dir()
    # and the choice survives
    monkeypatch.delenv("APPS_ROOT", raising=False)
    assert app_module.apps_root() == Path("D:/mine")


def test_stopping_a_recording_writes_the_file_the_app_waits_for(settings, tmp_path, monkeypatch):
    """A recording has no natural end. Started from the panel the app's
    input is closed, so this file is the only way to say when to stop."""
    root = tmp_path / "installs"
    d = root / "Bank Statements"
    d.mkdir(parents=True)
    (d / "bank_docs.py").write_text("# entry\n", encoding="utf-8")
    (d / "config.json").write_text(json.dumps({"output_dir": "."}), encoding="utf-8")
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"apps_root": str(root)}), encoding="utf-8")
    monkeypatch.setitem(app_module._RUNS, ("Bank Statements", "primary"),
                        {"action": "record", "recording": "00000000000000b2"})
    out = asyncio.run(app_module.api_record_stop(
        _Req({"app": "Bank Statements", "run": "00000000000000b2"})))
    assert out["stopping"] is True
    assert (d / "Diagnostics" / ".stop-recording-00000000000000b2").is_file()


@pytest.mark.parametrize("run", [None, "", 7])
def test_a_stop_that_names_no_recording_is_refused(settings, tmp_path, monkeypatch, run):
    """A tab from before the panel named its recordings sends no id, and
    could otherwise end a recording another tab started since."""
    root = tmp_path / "installs"
    d = root / "Bank Statements"
    d.mkdir(parents=True)
    (d / "bank_docs.py").write_text("# entry\n", encoding="utf-8")
    (d / "config.json").write_text(json.dumps({"output_dir": "."}), encoding="utf-8")
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"apps_root": str(root)}), encoding="utf-8")
    monkeypatch.setitem(app_module._RUNS, ("Bank Statements", "primary"),
                        {"action": "record", "recording": "00000000000000b2"})
    body = {"app": "Bank Statements"}
    if run is not None:
        body["run"] = run
    with pytest.raises(app_module.HTTPException) as e:
        asyncio.run(app_module.api_record_stop(_Req(body)))
    assert e.value.status_code == 400
    assert not (d / "Diagnostics").exists()


def test_a_recording_stop_follows_the_config_to_another_drive(settings, tmp_path, monkeypatch):
    root = tmp_path / "installs"
    d = root / "Bank Statements"
    d.mkdir(parents=True)
    (d / "bank_docs.py").write_text("# entry\n", encoding="utf-8")
    elsewhere = tmp_path / "D" / "Bank"
    elsewhere.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"output_dir": str(elsewhere)}),
                                   encoding="utf-8")
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"apps_root": str(root)}), encoding="utf-8")
    monkeypatch.setitem(app_module._RUNS, ("Bank Statements", "primary"),
                        {"action": "record", "recording": "00000000000000b2"})
    asyncio.run(app_module.api_record_stop(
        _Req({"app": "Bank Statements", "run": "00000000000000b2"})))
    assert (elsewhere / "Diagnostics" / ".stop-recording-00000000000000b2").is_file()


def test_an_unknown_app_cannot_be_told_to_stop(settings, tmp_path):
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"apps_root": str(tmp_path)}), encoding="utf-8")
    with pytest.raises(app_module.HTTPException) as e:
        asyncio.run(app_module.api_record_stop(_Req({"app": "../etc"})))
    assert e.value.status_code == 404


def test_stop_uses_the_app_the_recording_started_on():
    """The App list is not disabled during a run. Reading it back when Stop
    is pressed would write the sentinel into whichever provider happened to
    be selected, and the recording, watching its own folder, would never
    end."""
    js = app_module.HTML
    assert "body: JSON.stringify({ app: recordingApp, account: recordingAccount, run: recordingRun })" in js
    assert "body: JSON.stringify({ app: $('app').value })" not in js
    assert "recordingApp = (action === 'record') ? app : null;" in js
    assert "recordingAccount = account;" in js
    # And it is cleared both ways a run can finish, so the button cannot
    # fire against a recording that is already over.
    assert js.count("recordingApp = null;") >= 3


def test_the_panel_offers_record_and_tucks_it_behind_more():
    assert "record" in app_module.ACTIONS
    assert app_module.ACTIONS["record"]["flags"] == ["--record"]
    assert "record" in app_module.MORE_ACTIONS


def test_renaming_is_two_buttons_because_it_is_two_steps():
    """The first changes nothing and prints what it would do. A panel
    with one button would show a preview and leave nowhere to go."""
    assert app_module.ACTIONS["rename"]["flags"] == ["--rename"]
    assert app_module.ACTIONS["rename_apply"]["flags"] == ["--rename", "--apply"]
    for key in ("rename", "rename_apply"):
        assert key in app_module.MORE_ACTIONS, key


def test_the_preview_is_the_one_that_reads_as_harmless():
    """Whichever of the two is pressed by somebody not reading closely
    should be the one that changes nothing."""
    assert app_module.ACTIONS["rename"]["label"] == "Rename preview"
    assert "apply" in app_module.ACTIONS["rename_apply"]["label"].lower()
    assert "--apply" not in app_module.ACTIONS["rename"]["flags"]


def test_the_panel_says_what_the_two_buttons_do():
    text = app_module.HTML
    assert "Preview</b> lists the new name of each file you already have" in text
    assert "<b>Rename</b> then renames them" in text
    assert "only files PaperPull saved are touched" in text
    assert "Nothing is downloaded, and" in text


def test_a_rename_gets_the_flags_the_app_understands(settings, tmp_path):
    meta = {"accounts": ["primary"], "login_flag": "--login",
            "python": "py", "script": str(tmp_path / "x_receipts.py")}
    for action, expected in (("rename", ["--rename"]),
                             ("rename_apply", ["--rename", "--apply"])):
        cmd = app_module._build_cmd(meta, "primary", action)
        assert cmd[2:] == expected, action

# ---------------------------------------------------------------------------
# What adding a provider leaves behind
#
# Both of these were found by adding Costco and running it, not by a test.
# An install made from this panel could not import the shared core at all,
# and it ran with no account holder name, which is the one thing redaction
# needs to take a person's name out of a file before it is sent anywhere.
# ---------------------------------------------------------------------------

def _fake_venv(install, with_core=False):
    """A venv the way a real one is laid out on Windows."""
    site = install / ".venv" / "Lib" / "site-packages"
    site.mkdir(parents=True, exist_ok=True)
    if with_core:
        pkg = site / "paperpull_core"
        pkg.mkdir(exist_ok=True)
        (pkg / "__init__.py").write_text("# old\n", encoding="utf-8")
    return site


def test_an_install_with_a_venv_and_no_core_is_given_one(tmp_path, monkeypatch):
    """setup.bat installs the core from the repo two folders up, or from a
    wheel the packaged build ships. An install made from this panel sits in
    somebody's Documents folder and has neither, so setup finished cleanly
    and left a venv that could not import anything."""
    install = tmp_path / "Costco Receipts"
    install.mkdir()
    (install / "costco_receipts.py").write_text("def main(): pass\n", encoding="utf-8")
    site = _fake_venv(install)

    made = app_module.ensure_core(install)
    assert made, "nothing was seeded"
    assert (site / "paperpull_core" / "__init__.py").is_file()
    assert (site / "paperpull_core" / "recorder.py").is_file()


def test_seeding_the_core_is_idempotent(tmp_path):
    install = tmp_path / "Costco Receipts"
    install.mkdir()
    (install / "costco_receipts.py").write_text("def main(): pass\n", encoding="utf-8")
    _fake_venv(install)
    assert app_module.ensure_core(install)
    assert app_module.ensure_core(install) == []


def test_an_existing_core_is_updated_and_the_old_one_kept(tmp_path):
    """The reason this function existed before it could seed. An entry
    script written against a newer core than the copy in the venv dies on
    Login over a keyword the copy never heard of."""
    install = tmp_path / "Costco Receipts"
    install.mkdir()
    (install / "costco_receipts.py").write_text("def main(): pass\n", encoding="utf-8")
    site = _fake_venv(install, with_core=True)

    made = app_module.ensure_core(install)
    assert "paperpull_core/__init__.py" in made
    assert (site / "paperpull_core" / "__init__.py").read_text(encoding="utf-8") != "# old\n"
    backups = list((install / "Backups").rglob("paperpull_core/__init__.py"))
    assert backups and backups[0].read_text(encoding="utf-8") == "# old\n"


def test_an_install_with_no_venv_is_left_alone(tmp_path):
    """The packaged build has no venv. Its interpreter carries the core,
    so there is nothing to seed and nothing to break."""
    install = tmp_path / "Costco Receipts"
    install.mkdir()
    assert app_module.ensure_core(install) == []


def test_the_core_check_runs_even_after_the_file_sweep_has_been_done(tmp_path,
                                                                    monkeypatch):
    """The file sweep compares every shipped file byte for byte, so it runs
    once per panel run. setup.bat is run after the panel has already
    started, so a memo on the core check would leave the answer a restart
    away."""
    root = tmp_path / "installs"
    install = root / "Costco Receipts"
    install.mkdir(parents=True)
    (install / "costco_receipts.py").write_text("def main(): pass\n", encoding="utf-8")
    site = _fake_venv(install)
    monkeypatch.setattr(app_module, "apps_root", lambda: root)
    app_module._REFRESHED_ROOTS.add(str(root))
    try:
        out = app_module.refresh_installs()
    finally:
        app_module._REFRESHED_ROOTS.discard(str(root))
    assert "Costco Receipts" in out
    assert (site / "paperpull_core" / "__init__.py").is_file()


# An app's setup.bat inside a checkout installs the core editable from two
# folders up, which leaves only a finder in site-packages. Python asks that
# finder after its own search of site-packages, so a paperpull_core folder
# the panel copied in beside it won every import, and since refresh_installs
# passes over the checkout's own apps, nothing ever refreshed that copy.

def _checkout(tmp_path, monkeypatch):
    """A checkout the panel runs from, with one app of its own, and the
    panel pointed at it. The space in its name puts a %20 in the address
    pip records, so reading it back is tested too."""
    checkout = tmp_path / "my checkout"
    core = checkout / "core" / "paperpull_core"
    core.mkdir(parents=True)
    (core / "__init__.py").write_text("# the checkout's core\n", encoding="utf-8")
    (core / "recorder.py").write_text("# the checkout's recorder\n", encoding="utf-8")
    (checkout / "gui").mkdir()
    install = checkout / "apps" / "target"
    install.mkdir(parents=True)
    (install / "target_receipts.py").write_text("def main(): pass\n", encoding="utf-8")
    monkeypatch.setattr(app_module, "HERE", checkout / "gui")
    monkeypatch.setattr(app_module, "apps_root", lambda: checkout / "apps")
    return checkout, install


def _editable_venv(install, source, with_core=False, site_rel="Lib/site-packages"):
    """A venv with the core installed the way `pip install -e` leaves it, a
    finder and a dist-info whose direct_url.json says editable and where.
    The source is a folder or the address itself."""
    site = install / ".venv" / site_rel
    site.mkdir(parents=True, exist_ok=True)
    if with_core:
        (site / "paperpull_core").mkdir()
        (site / "paperpull_core" / "__init__.py").write_text("# old\n", encoding="utf-8")
    (site / "__editable__.paperpull_core-0.1.6.pth").write_text(
        "import __editable___paperpull_core_0_1_6_finder; "
        "__editable___paperpull_core_0_1_6_finder.install()\n", encoding="utf-8")
    info = site / "paperpull_core-0.1.6.dist-info"
    info.mkdir()
    url = source if isinstance(source, str) else source.as_uri()
    (info / "direct_url.json").write_text(json.dumps(
        {"dir_info": {"editable": True}, "url": url}), encoding="utf-8")
    return site


def _list_apps(root):
    """refresh_installs as the page calls it, on a fresh panel run and then
    on a later listing."""
    app_module._REFRESHED_ROOTS.discard(str(root))
    try:
        app_module.refresh_installs()
        app_module.refresh_installs()
    finally:
        app_module._REFRESHED_ROOTS.discard(str(root))


def test_a_checkout_app_on_an_editable_core_is_not_given_a_copy(tmp_path, monkeypatch):
    checkout, install = _checkout(tmp_path, monkeypatch)
    site = _editable_venv(install, checkout / "core")

    _list_apps(checkout / "apps")

    assert not (site / "paperpull_core").exists(), \
        "a copy now hides the checkout's core from this app"


@pytest.mark.parametrize("site_rel", ["Lib/site-packages", "lib/python3.12/site-packages"],
                         ids=["windows", "mac and linux"])
def test_a_copy_an_earlier_panel_left_over_an_editable_core_comes_out(tmp_path,
                                                                     monkeypatch,
                                                                     site_rel):
    """Every venv that met the old panel holds one, and it would hide the
    checkout's core from that app for good."""
    checkout, install = _checkout(tmp_path, monkeypatch)
    site = _editable_venv(install, checkout / "core", with_core=True, site_rel=site_rel)

    _list_apps(checkout / "apps")

    assert not (site / "paperpull_core").exists(), "the old copy still hides the core"
    left = [p.name for p in site.iterdir() if p.name.startswith("paperpull_core")]
    assert left == ["paperpull_core-0.1.6.dist-info"], left
    assert (checkout / "core" / "paperpull_core" / "__init__.py").read_text(
        encoding="utf-8") == "# the checkout's core\n"


def test_an_editable_core_whose_source_is_gone_still_gets_one(tmp_path, monkeypatch):
    """A checkout that was moved leaves the editable install pointing at
    nothing, and then the copy is the only core the app has."""
    checkout, install = _checkout(tmp_path, monkeypatch)
    site = _editable_venv(install, tmp_path / "moved away" / "core")

    _list_apps(checkout / "apps")

    assert (site / "paperpull_core" / "__init__.py").read_text(
        encoding="utf-8") == "# the checkout's core\n"


@pytest.mark.parametrize("url", ["file://[no end/core", "file:///C|/x|y/core",
                                 "not an address", "file:///core%00/x"])
def test_an_address_that_cannot_be_read_never_stops_the_listing(tmp_path, monkeypatch,
                                                                url):
    """pip never writes these, but a hand-edited file must not take the
    page's list of apps down with it. The venv is treated as having no
    editable core, as before."""
    checkout, install = _checkout(tmp_path, monkeypatch)
    site = _editable_venv(install, url)

    _list_apps(checkout / "apps")

    assert (site / "paperpull_core" / "__init__.py").is_file()


def test_an_address_naming_site_packages_itself_leaves_the_copy(tmp_path, monkeypatch):
    """Then the copy would count as its own editable source, and taking it
    out would leave the app no core at all."""
    checkout, install = _checkout(tmp_path, monkeypatch)
    site = install / ".venv" / "Lib" / "site-packages"
    _editable_venv(install, site, with_core=True)

    _list_apps(checkout / "apps")

    # The very same file, not one seeded again after it was taken out.
    assert (site / "paperpull_core" / "__init__.py").read_text(encoding="utf-8") == "# old\n"


def test_an_install_outside_the_checkout_keeps_this_panels_core(tmp_path, monkeypatch):
    """Its code is refreshed from this panel's templates on every panel
    run, so its core has to be this panel's as well, and an editable source
    can be some other, older checkout. Its copy is kept and kept current."""
    checkout, _ = _checkout(tmp_path, monkeypatch)
    install = tmp_path / "installs" / "Target Receipts"
    install.mkdir(parents=True)
    (install / "target_receipts.py").write_text("def main(): pass\n", encoding="utf-8")
    site = _editable_venv(install, checkout / "core", with_core=True)

    made = app_module.ensure_core(install)

    assert "paperpull_core/__init__.py" in made
    assert (site / "paperpull_core" / "__init__.py").read_text(
        encoding="utf-8") == "# the checkout's core\n"


def test_the_packaged_build_and_the_server_still_seed_and_refresh(tmp_path, monkeypatch):
    """Both keep the apps as templates/apps with no apps/ beside them, and
    neither is a checkout, even for an install inside the program's own
    folder. One with no core gets one, and a copy over an editable core is
    kept current as before."""
    program = tmp_path / "program"
    core = program / "core" / "paperpull_core"
    core.mkdir(parents=True)
    (core / "__init__.py").write_text("# the program's core\n", encoding="utf-8")
    (program / "gui").mkdir()
    template = program / "templates" / "apps" / "target"
    template.mkdir(parents=True)
    (template / "target_receipts.py").write_text("def main(): pass\n", encoding="utf-8")
    root = program / "accounts"
    bare = root / "Target Receipts"
    on_editable = root / "Target Receipts - second"
    for d in (bare, on_editable):
        d.mkdir(parents=True)
        (d / "target_receipts.py").write_text("def main(): pass\n", encoding="utf-8")
    monkeypatch.setattr(app_module, "HERE", program / "gui")
    monkeypatch.setattr(app_module, "apps_root", lambda: root)
    assert app_module._is_packaged()
    bare_site = _fake_venv(bare)
    editable_site = _editable_venv(on_editable, program / "core", with_core=True)

    _list_apps(root)

    for site in (bare_site, editable_site):
        assert (site / "paperpull_core" / "__init__.py").read_text(
            encoding="utf-8") == "# the program's core\n", site


def _link_folder(target, link):
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def test_a_linked_core_folder_over_an_editable_core_is_left_alone(tmp_path, monkeypatch):
    """The panel only ever copies files, so a link is somebody's own doing."""
    checkout, install = _checkout(tmp_path, monkeypatch)
    site = _editable_venv(install, checkout / "core")
    mine = tmp_path / "my core" / "paperpull_core"
    mine.mkdir(parents=True)
    (mine / "__init__.py").write_text("# mine\n", encoding="utf-8")
    try:
        _link_folder(mine, site / "paperpull_core")
    except OSError as e:
        pytest.skip("cannot make a folder link here (%s)" % e)

    _list_apps(checkout / "apps")

    assert (site / "paperpull_core" / "__init__.py").read_text(encoding="utf-8") == "# mine\n"
    assert (mine / "__init__.py").read_text(encoding="utf-8") == "# mine\n"


def test_a_new_install_is_given_the_account_holders_name(tmp_path, monkeypatch):
    """An app asks for this on its first run at a console. Started from
    this panel its stdin is closed, so it cannot ask, and an empty name is
    the one thing that stops redaction taking a person's name out of a
    survey or a recording."""
    root = tmp_path / "installs"
    root.mkdir()
    assert app_module.create_install(root, "costco", owner="Alex Morgan") == "created"
    cfg = json.loads((root / "Costco Receipts" / "config.json")
                     .read_text(encoding="utf-8"))
    assert cfg["owner"] == "Alex Morgan"
    # and nothing else in the example config was disturbed
    assert cfg["cdp_url"].endswith(":9268")


def test_a_new_install_without_a_name_still_works(tmp_path):
    root = tmp_path / "installs"
    root.mkdir()
    assert app_module.create_install(root, "costco") == "created"
    cfg = json.loads((root / "Costco Receipts" / "config.json")
                     .read_text(encoding="utf-8"))
    assert cfg["owner"] == ""


def test_the_panel_asks_for_the_name_before_it_makes_anything():
    js = app_module.HTML
    assert "Whose documents are these?" in js
    assert "body: JSON.stringify({root, providers: picked, owner, stores})" in js


def test_a_name_long_enough_to_be_an_attack_is_cut(tmp_path):
    root = tmp_path / "installs"
    root.mkdir()
    app_module.create_install(root, "costco", owner="x" * 500)
    cfg = json.loads((root / "Costco Receipts" / "config.json")
                     .read_text(encoding="utf-8"))
    assert len(cfg["owner"]) == 80


# -- the welcome's first step --------------------------------------------------

def _check(body):
    return asyncio.run(app_module.api_root_check(_Req(body)))


def test_the_welcome_says_what_is_wrong_with_a_folder_before_providers_are_chosen(settings, tmp_path):
    """It was refused only at Set up, two steps on and away from the field."""
    a_file = tmp_path / "notes.txt"
    a_file.write_text("x", encoding="utf-8")
    for body, words in (({"root": ""}, "Paste the folder path first"),
                        ({"root": "Documents/PaperPull"}, "full path"),
                        ({"root": str(a_file)}, "is a file, not a folder")):
        d = _check(body)
        assert d["ok"] is False and words in d["problem"], body


@pytest.mark.skipif(sys.platform == "win32" or os.geteuid() == 0, reason="permissions differ")
def test_a_folder_that_cannot_be_written_is_said_before_set_up(settings, tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        d = _check({"root": str(locked / "PaperPull")})
        assert d["ok"] is False and "cannot write there" in d["problem"]
    finally:
        locked.chmod(0o700)


def test_a_folder_not_made_yet_is_fine_and_holds_nothing(settings, tmp_path):
    d = _check({"root": str(tmp_path / "new" / "PaperPull")})
    assert d == {"ok": True, "root": str(tmp_path / "new" / "PaperPull"), "found": [],
                 "found_count": 0, "synced_by": ""}


def test_a_folder_already_holding_providers_names_them(settings, tmp_path):
    """Typed into the welcome, the obvious move for somebody who already has
    PaperPull folders, it used to ask them to choose providers again."""
    _installs(tmp_path, 8)
    (tmp_path / "Not a provider").mkdir()
    d = _check({"root": str(tmp_path)})
    assert d["ok"] and d["found_count"] == 8
    assert d["found"] == ["App %d" % i for i in range(6)], "the first few, in name order"


@pytest.mark.parametrize("parts, service", [
    (("Library", "Mobile Documents", "com~apple~CloudDocs", "PaperPull"), "iCloud Drive"),
    (("Library", "CloudStorage", "GoogleDrive-me@example.com", "My Drive", "PaperPull"), "Google Drive"),
    (("Library", "CloudStorage", "OneDrive-Personal", "PaperPull"), "OneDrive"),
    (("Dropbox", "PaperPull"), "Dropbox"),
    (("OneDrive - Contoso", "Documents", "PaperPull"), "OneDrive"),
    (("Documents", "PaperPull"), ""),
])
def test_a_folder_a_sync_service_keeps_is_named_so_sign_ins_are_not_synced(settings, tmp_path, parts, service):
    root = tmp_path.joinpath(*parts)
    assert app_module._synced_by(root) == service
    assert _check({"root": str(root)})["synced_by"] == service


def test_a_folder_slow_to_answer_never_holds_up_the_other_tabs(settings, tmp_path, monkeypatch):
    """The check read the folder on the event loop, so a path on a network
    share that is offline held every tab of the panel until the share gave
    up. Here the folder waits until the loop has answered something else."""
    _installs(tmp_path, 2)
    gate = threading.Event()
    real = app_module._root_problem

    def offline_share(raw):
        gate.wait(3)
        return real(raw)

    monkeypatch.setattr(app_module, "_root_problem", offline_share)

    async def both():
        check = asyncio.ensure_future(app_module.api_root_check(_Req({"root": str(tmp_path)})))
        await asyncio.sleep(0.2)
        answered_meanwhile = not check.done()
        gate.set()
        return answered_meanwhile, await check

    answered_meanwhile, d = asyncio.run(both())
    assert answered_meanwhile, "the loop waited for the folder"
    assert d["ok"] and d["found_count"] == 2


def test_set_up_refuses_what_the_welcome_said(settings, tmp_path):
    """The two use one check, so they never disagree."""
    a_file = tmp_path / "notes.txt"
    a_file.write_text("x", encoding="utf-8")
    with pytest.raises(fastapi.HTTPException) as e:
        asyncio.run(app_module.api_create(_Req({"root": str(a_file), "providers": ["github"]})))
    assert e.value.status_code == 400 and e.value.detail == _check({"root": str(a_file)})["problem"]


# -- a checkout nobody has set up ------------------------------------------------

@pytest.fixture
def checkout(settings, tmp_path, monkeypatch):
    """A repo's apps/ of templates, as a fresh clone has."""
    apps = _installs(tmp_path / "apps", 2)
    monkeypatch.setattr(app_module, "_DEFAULT_ROOT", apps)
    return apps


def test_a_fresh_checkout_is_shown_the_welcome_not_its_templates(checkout):
    """The README promises the welcome, and a run from apps/ would have
    written PDFs and sign-ins into the git tree."""
    assert app_module.fresh_checkout() is True
    assert app_module.api_apps()["fresh_checkout"] is True


def test_its_templates_are_not_called_already_set_up(checkout, monkeypatch):
    monkeypatch.setattr(app_module, "list_providers", lambda: [{"folder": "App 0"}])
    assert app_module.api_providers()["providers"][0]["installed"] is False


def test_somebody_already_running_from_apps_keeps_doing_so(checkout):
    (checkout / "App 1" / "config.json").write_text("{}", encoding="utf-8")
    assert app_module.fresh_checkout() is False


def test_a_chosen_folder_ends_it(checkout, settings, tmp_path):
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"apps_root": str(tmp_path)}), encoding="utf-8")
    assert app_module.fresh_checkout() is False


def test_an_environment_folder_a_package_and_a_server_are_never_one(checkout, monkeypatch, tmp_path):
    with monkeypatch.context() as m:
        m.setenv("APPS_ROOT", str(tmp_path))
        assert app_module.fresh_checkout() is False
    with monkeypatch.context() as m:
        m.setattr(app_module, "_is_packaged", lambda: True)
        assert app_module.fresh_checkout() is False
    with monkeypatch.context() as m:
        m.setattr(app_module.server_mode, "enabled", lambda: True)
        assert app_module.fresh_checkout() is False
    assert app_module.fresh_checkout() is True


def test_its_apps_folder_is_never_taken_for_the_paperpull_folder(checkout, settings, tmp_path):
    """Typed in the welcome, used from Settings, where it was filled in
    already, or where a history file goes, its templates read as providers
    set up, and each sign-in and document went into the git tree."""
    for root in (checkout, checkout / "App 0", checkout / "Mine"):
        assert app_module._root_check(str(root)) == {"ok": False, "problem": app_module.CHECKOUT_APPS}
        with pytest.raises(fastapi.HTTPException) as e:
            asyncio.run(app_module.api_create(_Req({"root": str(root), "providers": ["github"]})))
        assert e.value.status_code == 400 and e.value.detail == app_module.CHECKOUT_APPS
    for root in (checkout, checkout / "App 0"):
        with pytest.raises(fastapi.HTTPException) as e:
            _post({"root": str(root)})
        assert e.value.status_code == 400 and e.value.detail == app_module.CHECKOUT_APPS
    for raw in ("", str(checkout)):
        with pytest.raises(fastapi.HTTPException) as e:
            app_module._history_root(raw)
        assert e.value.status_code == 400 and e.value.detail == app_module.CHECKOUT_APPS
    assert not settings.exists(), "nothing was remembered"
    assert sorted(p.name for p in checkout.rglob("*")) == ["App 0", "App 1", "app0_docs.py", "app1_docs.py"]
    assert app_module.fresh_checkout() is True
    assert app_module._root_check(str(tmp_path / "PaperPull"))["ok"] is True


def test_once_somebody_runs_from_it_it_can_be_chosen(checkout):
    (checkout / "App 1" / "config.json").write_text("{}", encoding="utf-8")
    assert app_module._root_check(str(checkout))["ok"] is True
    assert _post({"root": str(checkout)})["apps"] == 2


def _in_the_page(script, arg):
    """`script` run in the panel's own page, in Playwright's own Chromium,
    from an invented address with nothing else answered, with META the
    /api/apps answer of a checkout whose apps/ holds one template."""
    sync_api = pytest.importorskip("playwright.sync_api")
    html = (app_module.HTML.replace("__FOOTER__", "").replace("__VERSION__", "0.0.0")
            .replace("__SERVER_BAR__", "").replace("__SERVER__", "false"))
    with sync_api.sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch()
        except sync_api.Error as e:
            pytest.skip("Playwright's own Chromium is not installed here, %s"
                        % str(e).strip().splitlines()[0])
        try:
            tab = chromium.new_page()

            def answer(route):
                if route.request.url == "http://panel.test/":
                    route.fulfill(status=200, content_type="text/html", body=html)
                else:
                    route.abort()
            tab.route("**/*", answer)
            tab.goto("http://panel.test/")
            tab.evaluate("""(fresh) => {
                META = {apps: {'Chase Statements': {accounts: ['primary']}}, apps_root: '/repo/apps',
                        root_source: 'default', fresh_checkout: fresh};
            }""", arg)
            return tab.evaluate(script)
        finally:
            chromium.close()


@pytest.mark.parametrize("fresh", [True, False], ids=["fresh checkout", "set up"])
def test_settings_names_no_folder_for_a_fresh_checkout(fresh):
    """Settings named its apps folder as the PaperPull folder, said each
    provider kept its documents and history in it, filled it in to be used,
    and listed its templates as accounts to give a documents folder."""
    root, why, typed, docs_hidden = _in_the_page("""() => {
        $('rootinput').value = '';
        renderSettings();
        return [$('root').textContent, $('rootwhy').textContent, $('rootinput').value,
                $('g-docscard').hidden];
    }""", fresh)
    if fresh:
        assert root == "None chosen yet" and typed == "" and docs_hidden
        assert "template" in why and "holding its documents" not in why
    else:
        assert root == typed == "/repo/apps" and not docs_hidden
        assert "holding its documents" in why


def test_a_folder_chosen_in_settings_from_a_fresh_checkout_opens_its_accounts():
    """Sent to Settings by the welcome, as somebody with no providers is, and
    so on to the ones just found, though the templates were in the list."""
    went = _in_the_page("""async () => {
        postJSON = async () => ({apps: 2});
        load = async () => {};
        location.hash = '#/settings';
        $('rootinput').value = '/home/pat/PaperPull';
        await saveRoot();
        return location.hash;
    }""", True)
    assert went == "#/"
