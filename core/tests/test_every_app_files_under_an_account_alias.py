"""Every app names {account} by its account_aliases, its download and its
Rename alike, and never downloads a document again for it (#281).

account_aliases is applied in naming.fields_of, which build_pdf_filename
asks for every name a download or Rename builds. So an app that names a
file through build_pdf_filename names it by the alias, and one that built
{account} any other way would not. This holds every app to it by running
its own code, as test_every_app_files_into_its_pattern_folders does for a
pattern's folders. Each statements app is built as it is at home from its
own code, with a made-up config and output folder and no browser. Two
documents of one date for two accounts are saved where the app's own
download saves them, under a pattern with {account} as a folder and an
alias for the first account only. Then the alias is taken out and put back,
the app's own Rename moving the file each time, the index and the run
state following, the other account's file never moved, and every record
kept under its key, done, with the account as the site lists it.

A purchase carries no account, so a receipt app has nothing to alias. An
app that keys a document by its date and title alone (Wealthfront) never
holds two of one day, and is held with one.

The census at the end holds that no app builds a name from a pattern's
fields itself, so build_pdf_filename stays the one way to {account}.
"""
import ast
import importlib.util
import sys
from pathlib import Path

import pytest

from paperpull_core import keys, naming
from paperpull_core import storage as core_storage

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_naming_folders import limit_for  # noqa: E402


def _module(name: str, alias: str):
    path = Path(__file__).with_name(name)
    spec = importlib.util.spec_from_file_location(alias, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


census = _module("test_every_app_renames_each_file_for_its_own_record.py",
                 "rename_census_for_aliases")
folders = _module("test_every_app_files_into_its_pattern_folders.py",
                  "folder_census_for_aliases")
APPS, IDS = census.APPS, census.IDS
ACCOUNTS = census.ACCOUNTS
ALIAS = "Everyday Card"
PATTERN = "[{account}/]{date:yyyy-mm-dd} {provider}[ {account}] {summary}"
RENAMED_ONE = "Renamed 1 file(s)"


@pytest.fixture
def home(request, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(naming, "_ACCOUNT_ALIASES", {}, raising=False)
    home = census.Home(request.param, tmp_path, monkeypatch, capsys)
    if not hasattr(home.mod, "Document"):
        pytest.skip("a purchase carries no account to alias")
    longest = max(len(f.name) for f in core_storage.spec().folders)
    home.config["max_path_length"] = limit_for(home.out / ("x" * longest))
    home.config["filename_pattern"] = PATTERN
    home._write_config()
    return home


def set_aliases(home, aliases):
    if aliases:
        home.config["account_aliases"] = aliases
    else:
        home.config.pop("account_aliases", None)
    home._write_config()


def where(home):
    """The folders of each account's file, and its file's name, after the
    index and the run state are shown to name it there."""
    found = folders.ledgers_follow(home, "account", ACCOUNTS)
    files = home.files()
    return {a: (found[a], files[census.body_of(a)].name) for a in ACCOUNTS}


def records(home) -> dict:
    app = home.build()
    return {k: (r.get("account"), keys.is_done(r)) for k, r in app.progress.data.items()
            if isinstance(r, dict)}


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_download_and_rename_name_an_account_by_its_alias(home):
    set_aliases(home, {ACCOUNTS[0]: ALIAS})
    app = home.build()
    pair = census.two_documents(home)
    if pair is None:
        # Its key is the date and the title alone (Wealthfront), so it
        # never holds two documents of one date and title. One is enough
        # to hold its {account} to the alias.
        one_document_by_its_alias(home, app)
        return
    for doc in pair:
        census.downloaded(app, doc)
    census.saved(app)
    at = where(home)
    assert at[ACCOUNTS[0]][0] == [ALIAS] and ALIAS in at[ACCOUNTS[0]][1], (
        "%s's download did not name the account by its alias, %s" % (home.app.name, at))
    assert at[ACCOUNTS[1]][0] == [ACCOUNTS[1]], (home.app.name, at)
    before = records(home)
    assert sorted(a for a, _ in before.values()) == sorted(ACCOUNTS), (home.app.name, before)
    said = home.rename()
    assert census.NAMED_ALREADY in said, (
        "%s's Rename would move what its download named\n%s" % (home.app.name, said[-1500:]))

    set_aliases(home, None)
    said = home.rename("--apply")
    assert RENAMED_ONE in said, said[-1500:]
    at = where(home)
    assert at[ACCOUNTS[0]][0] == [ACCOUNTS[0]] and ALIAS not in at[ACCOUNTS[0]][1], at
    assert not [p for p in home.out.rglob(ALIAS) if p.is_dir()], (
        "%s left the alias's folder behind" % home.app.name)

    set_aliases(home, {ACCOUNTS[0]: ALIAS})
    said = home.rename("--apply")
    assert RENAMED_ONE in said, said[-1500:]
    at = where(home)
    assert at[ACCOUNTS[0]][0] == [ALIAS], at
    assert at[ACCOUNTS[1]][0] == [ACCOUNTS[1]], at
    assert census.NAMED_ALREADY in home.rename(), home.app.name
    # The record keys, the accounts the site gave and every done mark are
    # what they were, so no document is downloaded again.
    assert records(home) == before, home.app.name
    assert all(done for _, done in before.values()), before
    assert home.browser.asked == 0, "Rename reached for a browser"


def one_document_by_its_alias(home, app):
    """One document of the first account, downloaded under the alias, then
    the alias taken out and put back, Rename moving it each time, its
    ledgers following and its record kept."""
    Document = home.mod.Document
    category = (home.config.get("document_types") or ["Statement"])[0]
    doc = Document(title=census.TITLE, category=category, summary="Monthly Statement",
                   date=census.DATE, account=ACCOUNTS[0])
    assert doc.account == ACCOUNTS[0], home.app.name
    # Wealthfront plans the path with no folder made and makes it once the
    # file has arrived (unique_path make=False), so the folder the planned
    # path names is made here, as its arrival makes it.
    real = census.where_its_download_saves

    def saves_into_its_folder(app, doc, filename):
        path = real(app, doc, filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(census, "where_its_download_saves", saves_into_its_folder)
        census.downloaded(app, doc)
    census.saved(app)

    def at():
        app = home.build()
        files = home.files()
        assert list(files) == [census.body_of(ACCOUNTS[0])], (home.app.name, files)
        path = files[census.body_of(ACCOUNTS[0])]
        record = app.progress.get(doc.key)
        assert record and Path(record["pdf_path"]) == path, (home.app.name, record)
        assert [r for r in app.index_csv.read_all() if Path(r["PDF Full Path"]) == path]
        return folders.filed_in(app, path), path.name

    assert at()[0] == [ALIAS] and ALIAS in at()[1], (home.app.name, at())
    before = records(home)
    assert census.NAMED_ALREADY in home.rename(), home.app.name
    set_aliases(home, None)
    said = home.rename("--apply")
    assert RENAMED_ONE in said, said[-1500:]
    assert at()[0] == [ACCOUNTS[0]], (home.app.name, at())
    set_aliases(home, {ACCOUNTS[0]: ALIAS})
    said = home.rename("--apply")
    assert RENAMED_ONE in said, said[-1500:]
    assert at()[0] == [ALIAS], (home.app.name, at())
    assert records(home) == before and list(before.values()) == [(ACCOUNTS[0], True)], before
    assert home.browser.asked == 0, "Rename reached for a browser"


# -- no app builds a name from a pattern's fields itself ---------------------------

BUILDERS = {"fields_of", "render", "render_path", "preview"}


def builds_names_itself(app: Path) -> list:
    """Each call in an app's own code to a naming function that builds a
    name from fields, which would name {account} without its alias."""
    found = []
    for path in sorted(app.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("naming"):
                found += ["%s imports %s" % (path.name, a.name) for a in node.names
                          if a.name in BUILDERS]
            if (isinstance(node, ast.Attribute) and node.attr in BUILDERS
                    and isinstance(node.value, ast.Name) and node.value.id == "naming"):
                found.append("%s calls naming.%s" % (path.name, node.attr))
    return found


def test_there_are_apps_to_check():
    assert len(APPS) > 100


@pytest.mark.parametrize("app", APPS, ids=IDS)
def test_no_app_builds_a_name_from_a_patterns_fields_itself(app):
    assert builds_names_itself(app) == []


def test_the_census_finds_a_name_built_from_the_fields(tmp_path):
    (tmp_path / "x_docs.py").write_text(
        "from paperpull_core import naming\n"
        "from paperpull_core.naming import render_path\n"
        "name = naming.fields_of(record)\n", encoding="utf-8")
    assert builds_names_itself(tmp_path) == ["x_docs.py imports render_path",
                                             "x_docs.py calls naming.fields_of"]
