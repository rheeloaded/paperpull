"""Every app names {kind} by its kind_aliases, its download and its Rename
alike, and never downloads a document again for it (#300).

kind_aliases is applied where build_pdf_filename builds every name a
download or Rename asks for, so an app that names a file through it names
its kind by the alias. Each statements app is built as it is at home from
its own code, with a made-up config and output folder and no browser. One
document is saved where the app's own download saves it, under a pattern
with {kind} as a folder. Then the kind is given a name of its own, and the
app's own Rename moves the file into a folder of that name, the index and
the run state following, and the record kept under its key, done, with the
category it had. Taken out again, Rename moves the file back.
"""
import importlib.util
from pathlib import Path

import pytest

from paperpull_core import keys, naming
from paperpull_core import storage as core_storage


def _module(name: str, alias: str):
    path = Path(__file__).with_name(name)
    spec = importlib.util.spec_from_file_location(alias, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


census = _module("test_every_app_renames_each_file_for_its_own_record.py",
                 "rename_census_for_kinds")
folders = _module("test_every_app_files_into_its_pattern_folders.py",
                  "folder_census_for_kinds")
from test_naming_folders import limit_for  # noqa: E402

APPS, IDS = census.APPS, census.IDS
ALIAS = "Meine Unterlagen"
PATTERN = "[{kind}/]{date:yyyy-mm-dd} {provider} {summary}"
RENAMED_ONE = "Renamed 1 file(s)"
ACCOUNT = census.ACCOUNTS[0]


@pytest.fixture
def home(request, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(naming, "_KIND_ALIASES", {}, raising=False)
    home = census.Home(request.param, tmp_path, monkeypatch, capsys)
    if not hasattr(home.mod, "Document"):
        pytest.skip("held by the receipt apps' own naming tests")
    longest = max(len(f.name) for f in core_storage.spec().folders)
    home.config["max_path_length"] = limit_for(home.out / ("x" * longest))
    home.config["filename_pattern"] = PATTERN
    home._write_config()
    return home


def set_kinds(home, kinds):
    if kinds:
        home.config["kind_aliases"] = kinds
    else:
        home.config.pop("kind_aliases", None)
    home._write_config()


def records(home) -> dict:
    app = home.build()
    return {k: (r.get("category"), keys.is_done(r)) for k, r in app.progress.data.items()
            if isinstance(r, dict)}


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_download_and_rename_name_a_kind_by_its_alias(home):
    app = home.build()
    Document = home.mod.Document
    category = (home.config.get("document_types") or ["Statement"])[0]
    doc = Document(title=census.TITLE, category=category, summary="Monthly Statement",
                   date=census.DATE, account=ACCOUNT)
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
        assert len(files) == 1, (home.app.name, files)
        (path,) = files.values()
        record = app.progress.get(doc.key)
        assert record and Path(record["pdf_path"]) == path, (home.app.name, record)
        assert [r for r in app.index_csv.read_all() if Path(r["PDF Full Path"]) == path]
        return folders.filed_in(app, path)

    first = at()
    if not first:
        pytest.skip("its download names no kind")
    (kind,) = first
    before = records(home)

    set_kinds(home, {kind.upper(): ALIAS})
    said = home.rename("--apply")
    assert RENAMED_ONE in said, (home.app.name, said[-1500:])
    assert at() == [ALIAS], (home.app.name, at())
    assert census.NAMED_ALREADY in home.rename(), home.app.name

    set_kinds(home, None)
    said = home.rename("--apply")
    assert RENAMED_ONE in said, (home.app.name, said[-1500:])
    assert at() == [kind], (home.app.name, at())
    assert not [p for p in home.out.rglob(ALIAS) if p.is_dir()], home.app.name
    # The record keys, the category the app gave and every done mark are
    # what they were, so no document is downloaded again.
    assert records(home) == before and all(d for _, d in before.values()), before
    assert home.browser.asked == 0, "Rename reached for a browser"
