"""A brand-new user, who has nothing to point at.

The first version of the panel asked "where are your downloaders?", which is a
question somebody who has never used this cannot answer. These pin down the
path that replaced it: choose a folder, tick providers, and have the installs
made from the shipped templates.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
app_module = pytest.importorskip("app")
fastapi = pytest.importorskip("fastapi")


@pytest.fixture
def settings(tmp_path, monkeypatch):
    p = tmp_path / "settings" / "settings.json"
    monkeypatch.setattr(app_module, "_settings_path", lambda: p)
    monkeypatch.delenv("APPS_ROOT", raising=False)
    return p


@pytest.fixture
def templates(tmp_path, monkeypatch):
    """Two fake provider templates, with the junk a repo checkout leaves
    beside the code, so the copy filter is actually exercised."""
    root = tmp_path / "templates" / "apps"
    for slug, provider, kind in (("bank", "Bank", "DOCUMENT"),
                                 ("shop", "Shop", "RECEIPT")):
        d = root / slug
        d.mkdir(parents=True)
        (d / ("%s_docs.py" % slug)).write_text("# entry\n", encoding="utf-8")
        (d / ("%s_site.py" % slug)).write_text("# site\n", encoding="utf-8")
        (d / "storage.py").write_text(
            'SPEC = AppSpec(\n    provider="%s",\n    kind=%s,\n)\n' % (provider, kind),
            encoding="utf-8")
        (d / "config.example.json").write_text(
            json.dumps({"cdp_url": "http://127.0.0.1:9299", "output_dir": "."}),
            encoding="utf-8")
        # things that must never be copied into a new install
        (d / ".venv" / "Scripts").mkdir(parents=True)
        (d / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
        (d / "tests").mkdir()
        (d / "tests" / "test_x.py").write_text("", encoding="utf-8")
        (d / "progress.json").write_text("{}", encoding="utf-8")
        (d / "config.json").write_text('{"owner": "Someone Real"}', encoding="utf-8")
        (d / ("%s-browser-profile" % slug)).mkdir()
        (d / ("%s-browser-profile" % slug) / "Cookies").write_bytes(b"secret")
        # the double-click launchers a checkout ships
        (d / "setup.bat").write_text("@echo off", encoding="utf-8")
        (d / "login.command").write_text("#!/bin/bash", encoding="utf-8")
        # and the one that also runs on the packaged app's own Python
        (d / "review_names.bat").write_text("@echo off", encoding="utf-8")
        (d / "review_names.command").write_text("#!/bin/bash", encoding="utf-8")
    monkeypatch.setattr(app_module, "_templates_root", lambda: root)
    monkeypatch.setattr(app_module, "_provider_notes",
                        lambda: {"bank": {"documents": "Statements", "category": "Bank"}})
    return root


class _Req:
    def __init__(self, body):
        self._body = body

    async def json(self):
        return self._body


def _create(body):
    return asyncio.run(app_module.api_create(_Req(body)))


# -- what is offered ---------------------------------------------------------

def test_providers_are_listed_with_what_they_download(templates, settings):
    got = {p["slug"]: p for p in app_module.list_providers()}
    assert set(got) == {"bank", "shop"}
    assert got["bank"]["provider"] == "Bank"
    assert got["bank"]["documents"] == "Statements"
    assert got["shop"]["kind"] == "RECEIPT"


def test_install_folders_follow_the_existing_naming_convention(templates, settings):
    """"Chase Statements", "Amazon Receipts". A folder made here should sit
    naturally beside one made by hand."""
    got = {p["slug"]: p["folder"] for p in app_module.list_providers()}
    assert got == {"bank": "Bank Statements", "shop": "Shop Receipts"}


def test_a_suggested_folder_is_offered_so_nothing_has_to_be_typed(templates, settings):
    d = app_module.api_providers()
    assert d["templates"] is True
    assert d["suggested_root"].endswith("PaperPull")


def test_already_installed_providers_are_marked(templates, settings, tmp_path):
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    marks = {p["slug"]: p["installed"] for p in app_module.api_providers()["providers"]}
    assert marks == {"bank": True, "shop": False}


# -- creating an install -----------------------------------------------------

def test_setup_creates_the_folder_and_an_install_per_provider(templates, settings, tmp_path):
    home = tmp_path / "does-not-exist-yet" / "PaperPull"
    got = _create({"root": str(home), "providers": ["bank", "shop"]})
    assert sorted(got["created"]) == ["bank", "shop"]
    assert (home / "Bank Statements" / "bank_docs.py").is_file()
    assert (home / "Shop Receipts" / "shop_docs.py").is_file()
    assert app_module.apps_root() == home.resolve(), "the folder was not remembered"


def test_the_example_config_becomes_the_real_one(templates, settings, tmp_path):
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    cfg = json.loads((home / "Bank Statements" / "config.json").read_text(encoding="utf-8"))
    assert cfg["cdp_url"] == "http://127.0.0.1:9299"


def test_nothing_personal_from_the_template_is_copied(templates, settings, tmp_path):
    """A template in a repo checkout can have a venv, tests, a real config, a
    signed-in profile and a download history sitting beside the code. None of
    that belongs in a stranger's fresh install."""
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    d = home / "Bank Statements"
    assert not (d / ".venv").exists()
    assert not (d / "tests").exists()
    assert not (d / "progress.json").exists()
    assert not (d / "bank-browser-profile").exists()
    cfg = json.loads((d / "config.json").read_text(encoding="utf-8"))
    assert "Someone Real" not in json.dumps(cfg), "the template's real config leaked"


def test_runtime_data_from_a_checkout_never_reaches_an_install(templates, settings, tmp_path):
    source = templates / "bank"
    private = (
        "last-listing.json", "panel-runs.json", "panel-runs.json.tmp",
        "new-this-run.txt", "run-summary.txt", "Bank Document Index.csv",
        "Bank Document Index.CSV.BAK", "statement.PDF", "statement.zip",
        "run.log", "progress.json.bak", "config.json.save", "plans.json",
        "plans.json.bak", "other.json.orig", "ing-accounts.json", "account-names.json",
        "scalable-transactions.json", "last-listing.json.0123456789abcdef",
        # The panel's own notes in an account folder, which name accounts.
        "panel-accepted-gaps.json", "panel-checked.json", "panel-done.json",
        "documents-folders.json", "documents-folders-flat.json",
        "documents-filed-flat.json",
    )
    for name in private:
        (source / name).write_text("source account data", encoding="utf-8")

    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    installed = home / "Bank Statements"
    for name in private:
        assert not (installed / name).exists(), name
        (installed / name).write_text("own account data", encoding="utf-8")

    (source / "bank_site.py").write_text("# updated\n", encoding="utf-8")
    assert "bank_site.py" in app_module.refresh_install_code(installed, source)
    for name in private:
        assert (installed / name).read_text(encoding="utf-8") == "own account data", name


def test_a_checkout_keeps_the_launchers_in_a_new_install(templates, settings, tmp_path):
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    d = home / "Bank Statements"
    assert (d / "setup.bat").exists()
    assert (d / "login.command").exists()


def test_the_packaged_app_leaves_the_launchers_out(templates, settings, tmp_path, monkeypatch):
    """Inside the package there is no per-app venv and no system Python, so
    every launcher fails the moment it is double-clicked. A new user opening
    the folder and trying setup.bat first is the exact path they would take,
    so the files are not there to try."""
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    d = home / "Bank Statements"
    assert not (d / "setup.bat").exists()
    assert not (d / "login.command").exists()
    assert (d / "bank_docs.py").exists(), "the code itself must still be copied"
    assert (d / "config.json").exists()


def test_the_packaged_app_ships_review_names_which_finds_its_python(templates, settings, tmp_path,
                                                                    monkeypatch):
    """review_names asks for one name at a time, so it cannot run in the
    panel, and it looks for the app's own Python when the folder has no
    setup file. So it is the one double-click file a packaged install gets,
    in a new install and, on the next refresh, in one made before it
    shipped."""
    monkeypatch.setattr(app_module, "_is_packaged", lambda: True)
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    d = home / "Bank Statements"
    assert (d / "review_names.bat").is_file()
    assert (d / "review_names.command").is_file()

    (d / "review_names.bat").unlink()
    (d / "review_names.command").unlink()
    changed = app_module.refresh_install_code(d, templates / "bank")
    assert "review_names.bat" in changed and "review_names.command" in changed
    assert (d / "review_names.command").is_file()
    assert not (d / "setup.bat").exists() and not (d / "login.command").exists()


def test_an_existing_install_is_never_overwritten(templates, settings, tmp_path):
    """The folder may hold years of history."""
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    marker = home / "Bank Statements" / "progress.json"
    marker.write_text('{"id:1": {"downloaded_ok": true}}', encoding="utf-8")
    got = _create({"root": str(home), "providers": ["bank"]})
    assert got["existed"] == ["bank"] and got["created"] == []
    assert "id:1" in marker.read_text(encoding="utf-8")


# -- refusals ----------------------------------------------------------------

def test_an_unknown_provider_is_refused(templates, settings, tmp_path):
    with pytest.raises(fastapi.HTTPException) as e:
        _create({"root": str(tmp_path / "h"), "providers": ["../../etc"]})
    assert e.value.status_code == 400


def test_no_providers_is_refused(templates, settings, tmp_path):
    with pytest.raises(fastapi.HTTPException) as e:
        _create({"root": str(tmp_path / "h"), "providers": []})
    assert e.value.status_code == 400


def test_a_relative_folder_is_refused(templates, settings):
    with pytest.raises(fastapi.HTTPException) as e:
        _create({"root": "Documents/PaperPull", "providers": ["bank"]})
    assert e.value.status_code == 400


def test_the_page_cannot_override_the_environment(templates, settings, tmp_path, monkeypatch):
    monkeypatch.setenv("APPS_ROOT", str(tmp_path))
    with pytest.raises(fastapi.HTTPException) as e:
        _create({"root": str(tmp_path / "h"), "providers": ["bank"]})
    assert e.value.status_code == 409


def test_no_templates_means_an_honest_empty_list(settings, monkeypatch):
    """A checkout with APPS_ROOT pointed elsewhere has nothing to make
    installs from, and should say so rather than offer an empty picker."""
    monkeypatch.setattr(app_module, "_templates_root", lambda: None)
    d = app_module.api_providers()
    assert d["templates"] is False
    assert d["providers"] == []


# -- removing a provider -----------------------------------------------------

def _remove(body):
    return asyncio.run(app_module.api_remove(_Req(body)))


def test_removing_moves_the_folder_aside_and_deletes_nothing(templates, settings, tmp_path):
    """The one action in the panel that could destroy something, so it does
    not. PDFs not yet filed elsewhere, the history and the signed-in profile
    all survive, in a Removed folder the person can delete deliberately."""
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    inst = home / "Bank Statements"
    (inst / "Statements").mkdir()
    (inst / "Statements" / "2026-01-31 Statement.pdf").write_bytes(b"%PDF-1.7 x")
    (inst / "progress.json").write_text('{"id:1": {"downloaded_ok": true}}', encoding="utf-8")
    (inst / "bank-browser-profile").mkdir()
    (inst / "bank-browser-profile" / "Cookies").write_bytes(b"session")

    got = _remove({"app": "Bank Statements"})

    assert not inst.exists(), "still listed under the root"
    moved = Path(got["moved_to"])
    assert moved.parent == home / "Removed"
    assert (moved / "Statements" / "2026-01-31 Statement.pdf").read_bytes() == b"%PDF-1.7 x"
    assert "id:1" in (moved / "progress.json").read_text(encoding="utf-8")
    assert (moved / "bank-browser-profile" / "Cookies").read_bytes() == b"session"
    assert got["pdfs"] == 1 and got["history"] == 1 and got["profile"] is True


def test_a_removed_provider_no_longer_appears_and_can_be_added_again(templates, settings, tmp_path):
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    _remove({"app": "Bank Statements"})
    assert app_module._looks_like_installs(home) == 0
    marks = {p["slug"]: p["installed"] for p in app_module.api_providers()["providers"]}
    assert marks["bank"] is False, "still shown as installed after removal"
    got = _create({"root": str(home), "providers": ["bank"]})
    assert got["created"] == ["bank"], "could not be set up again after removal"


def test_removing_twice_keeps_both_copies(templates, settings, tmp_path):
    """Remove, set up again, remove again. The second copy must not overwrite
    the first in Removed, because the first may hold history the second does
    not."""
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    first = Path(_remove({"app": "Bank Statements"})["moved_to"])
    _create({"root": str(home), "providers": ["bank"]})
    second = Path(_remove({"app": "Bank Statements"})["moved_to"])
    assert first.exists() and second.exists() and first != second


def test_a_running_provider_cannot_be_removed(templates, settings, tmp_path):
    """Pulling the folder out from under a live download would be worse than
    any of the things removal is careful about."""
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    app_module._RUNNING.add("Bank Statements")
    try:
        with pytest.raises(fastapi.HTTPException) as e:
            _remove({"app": "Bank Statements"})
        assert e.value.status_code == 409
        assert (home / "Bank Statements").exists()
    finally:
        app_module._RUNNING.discard("Bank Statements")


def test_only_a_discovered_app_can_be_removed(templates, settings, tmp_path):
    """The name must be one the panel found itself, so nothing outside the
    root can ever be named, however it is spelled."""
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    (tmp_path / "elsewhere").mkdir()
    for name in ("../elsewhere", r"..\elsewhere", "elsewhere", "Removed", ""):
        with pytest.raises(fastapi.HTTPException) as e:
            _remove({"app": name})
        assert e.value.status_code == 404, name
    assert (tmp_path / "elsewhere").exists()
    assert (home / "Bank Statements").exists()


# -- an upgrade reaches the installs that already exist ----------------------

def test_an_upgrade_refreshes_the_code_in_an_existing_install(templates, settings, tmp_path):
    """The first AT&T tester installed the release with the repair, clicked
    Diagnose, and sent back a survey from the old code. An install was
    copied once and never touched again."""
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    d = home / "Bank Statements"
    marker = d / "progress.json"
    marker.write_text('{"id:1": {"downloaded_ok": true}}', encoding="utf-8")
    (d / "config.json").write_text('{"owner": "Me", "cdp_url": "http://127.0.0.1:9299"}', encoding="utf-8")
    (templates / "bank" / "bank_site.py").write_text("# site, repaired\n", encoding="utf-8")
    (templates / "bank" / "document_rules.json").write_text('{"statement_rules": []}', encoding="utf-8")

    app_module._REFRESHED_ROOTS.clear()
    got = app_module.refresh_installs()
    # The config entry is the settings top-up. This install's config was
    # written by hand above and never had output_dir, which the template
    # ships, so the refresh adds it rather than leaving the install a
    # setting behind.
    assert got == {"Bank Statements": ["bank_site.py", "document_rules.json",
                                       "config.json: output_dir"]}
    assert (d / "bank_site.py").read_text(encoding="utf-8") == "# site, repaired\n"
    assert (d / "document_rules.json").is_file(), "a file the template gained is added"
    assert "id:1" in marker.read_text(encoding="utf-8"), "history is not code"
    assert '"Me"' in (d / "config.json").read_text(encoding="utf-8"), "config is not code"
    backups = list((d / "Backups").glob("code-*/bank_site.py"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == "# site\n"

    app_module._REFRESHED_ROOTS.clear()
    assert app_module.refresh_installs() == {}, "a second look changes nothing"


def test_an_upgrade_names_the_files_it_replaced_in_name_order(templates, settings, tmp_path,
                                                              monkeypatch):
    """NTFS lists a folder in name order, so on Windows the test above passes
    whatever order the refresh keeps. APFS does not, and on a Mac that test
    got the right files in another order (#111). Here every folder lists
    backwards, which no filesystem promises not to do."""
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    d = home / "Bank Statements"
    for name in ("bank_docs.py", "bank_site.py", "storage.py"):
        (templates / "bank" / name).write_text("# repaired\n", encoding="utf-8")
    listed = Path.rglob
    monkeypatch.setattr(Path, "rglob",
                        lambda self, pattern, **kw: reversed(list(listed(self, pattern, **kw))))
    assert app_module.refresh_install_code(d, templates / "bank") == [
        "bank_docs.py", "bank_site.py", "storage.py"]


def test_a_renamed_install_folder_still_gets_its_providers_code(templates, settings, tmp_path):
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    (home / "Bank Statements").rename(home / "My Bank")
    (templates / "bank" / "bank_site.py").write_text("# v2\n", encoding="utf-8")
    app_module._REFRESHED_ROOTS.clear()
    assert app_module.refresh_installs() == {"My Bank": ["bank_site.py"]}


def test_a_running_install_is_left_alone_until_it_finishes(templates, settings, tmp_path):
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["bank"]})
    (templates / "bank" / "bank_site.py").write_text("# v2\n", encoding="utf-8")
    app_module._RUNNING.add("Bank Statements")
    try:
        app_module._REFRESHED_ROOTS.clear()
        assert app_module.refresh_installs() == {}
    finally:
        app_module._RUNNING.discard("Bank Statements")
    assert (home / "Bank Statements" / "bank_site.py").read_text(encoding="utf-8") == "# site\n"


def test_the_apps_root_that_is_the_templates_folder_is_not_refreshed_onto_itself(templates, settings, monkeypatch):
    monkeypatch.setattr(app_module, "apps_root", lambda: templates)
    app_module._REFRESHED_ROOTS.clear()
    assert app_module.refresh_installs() == {}
    assert not (templates / "bank" / "Backups").exists()


# -- a second person, from the panel -----------------------------------------

def _account(body):
    return asyncio.run(app_module.api_account(_Req(body)))


def test_a_second_account_is_made_from_the_panel(templates, settings, tmp_path):
    """A packaged Mac install has no paperpull on the PATH, so the terminal
    command for a second account was out of reach (issue #39). The panel
    makes it, and the Account dropdown then lists it."""
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["shop"]})
    got = _account({"app": "Shop Receipts", "label": "Spouse", "owner": "Jane Doe"})
    assert got["account"] == "spouse" and got["config"] == "config.spouse.json"
    inst = home / "Shop Receipts"
    cfg = json.loads((inst / "config.spouse.json").read_text(encoding="utf-8"))
    assert cfg["owner"] == "Jane Doe"
    assert cfg["cdp_url"] == "http://127.0.0.1:9400"          # its own port, from 9400 up
    assert (home / "Shop Receipts - spouse").is_dir()          # its own folder, beside the first
    assert app_module.discover_apps()["Shop Receipts"]["accounts"] == ["primary", "spouse"]
    cmd = app_module._build_cmd(app_module.discover_apps()["Shop Receipts"], "spouse", "pilot")
    assert cmd[-2:] == ["--config", "config.spouse.json"]


def test_a_bad_label_or_a_repeat_is_refused_and_nothing_is_overwritten(templates, settings, tmp_path):
    home = tmp_path / "home"
    _create({"root": str(home), "providers": ["shop"]})
    _account({"app": "Shop Receipts", "label": "spouse"})
    before = (home / "Shop Receipts" / "config.spouse.json").read_text(encoding="utf-8")
    for bad in ("", "primary", "../x", "a b", "spouse"):
        with pytest.raises(fastapi.HTTPException) as e:
            _account({"app": "Shop Receipts", "label": bad})
        assert e.value.status_code in (400, 409), bad
    with pytest.raises(fastapi.HTTPException) as e:
        _account({"app": "Nope", "label": "spouse"})
    assert e.value.status_code == 404
    assert (home / "Shop Receipts" / "config.spouse.json").read_text(encoding="utf-8") == before


# -- settings a provider gained after the install was made --------------------

def _install(tmp_path, template, current):
    import json as _json
    d = tmp_path / "Provider"
    d.mkdir()
    (d / "config.example.json").write_text(_json.dumps(template), encoding="utf-8")
    (d / "config.json").write_text(_json.dumps(current), encoding="utf-8")
    return d


def test_a_setting_the_template_gained_reaches_an_existing_install(tmp_path):
    """config.example.json becomes config.json once, when an install is
    made, and was never looked at again. That is how the wrong-document
    check came to be on in six templates and off in all six installs."""
    import json as _json

    d = _install(tmp_path, {"a": 1, "refuse_wrong_documents": True}, {"a": 1})
    added = app_module.ensure_settings(d, "t")
    assert added == ["refuse_wrong_documents"]
    assert _json.loads((d / "config.json").read_text(encoding="utf-8"))[
        "refuse_wrong_documents"] is True


def test_a_value_somebody_changed_is_never_overwritten(tmp_path):
    """The whole reason this adds rather than merges. An install's port,
    its output folder and its owner are theirs."""
    import json as _json

    d = _install(tmp_path, {"cdp_url": "http://127.0.0.1:9250", "new": 2},
                 {"cdp_url": "http://127.0.0.1:9999"})
    app_module.ensure_settings(d, "t")
    cfg = _json.loads((d / "config.json").read_text(encoding="utf-8"))
    assert cfg["cdp_url"] == "http://127.0.0.1:9999"
    assert cfg["new"] == 2


def test_a_setting_the_template_dropped_is_left_alone(tmp_path):
    """An old setting still doing a job is not this function's business."""
    import json as _json

    d = _install(tmp_path, {"a": 1}, {"a": 1, "retired": "keep me"})
    app_module.ensure_settings(d, "t")
    assert _json.loads((d / "config.json").read_text(encoding="utf-8"))[
        "retired"] == "keep me"


def test_the_comment_keys_are_not_copied_in(tmp_path):
    """A template explains itself with // keys. A live config does not
    need the essay."""
    d = _install(tmp_path, {"//why": "because", "real": 1}, {})
    assert app_module.ensure_settings(d, "t") == ["real"]


def test_nothing_to_add_writes_nothing(tmp_path):
    d = _install(tmp_path, {"a": 1}, {"a": 2})
    before = (d / "config.json").read_bytes()
    assert app_module.ensure_settings(d, "t") == []
    assert (d / "config.json").read_bytes() == before


def test_the_config_is_backed_up_before_it_is_written(tmp_path):
    d = _install(tmp_path, {"a": 1, "b": 2}, {"a": 1})
    app_module.ensure_settings(d, "stamp")
    assert (d / "Backups" / "code-stamp" / "config.json").is_file()


def test_an_install_with_no_config_is_left_alone(tmp_path):
    d = tmp_path / "Provider"
    d.mkdir()
    assert app_module.ensure_settings(d, "t") == []


def test_a_config_that_will_not_parse_is_never_rewritten(tmp_path):
    d = tmp_path / "Provider"
    d.mkdir()
    (d / "config.example.json").write_text('{"a": 1}', encoding="utf-8")
    (d / "config.json").write_text("{ this is not json", encoding="utf-8")
    assert app_module.ensure_settings(d, "t") == []
    assert (d / "config.json").read_text(encoding="utf-8") == "{ this is not json"
