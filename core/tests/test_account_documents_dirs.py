"""A documents folder per account (#201).

An account's config can name account_documents_dirs:
    "documents_dir": "/path/to/Default",
    "account_documents_dirs": {
        "Checking 1111": "/path/to/Banking",
        "Credit Card 2222": "/path/to/CreditCards"
    }

Each entry is held to the same safety rules as documents_dir (a full path,
not inside a browser profile, not holding/inside output_dir, inside data folder
on server). If an entry fails validation, it is refused and falls back to
documents_dir.

The Move (PAPERPULL_MOVE_DOCUMENTS=1) takes each account's documents to its own
folder, with ledgers and records following.

When an account listed in account_documents_dirs was not matched among the
listed accounts, a diagnostic warning is given to alert the user that the site
may have renamed the account.
"""

import json
import os
import sys
from types import SimpleNamespace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from paperpull_core import renaming, storage
from paperpull_core.storage import Paths
from test_documents_folder import (ACCOUNTS, BEFORE, FIRST, SECOND, Office,
                                   body_of, moving)

DATE = "2026-09-12"


@pytest.fixture(autouse=True)
def no_pattern():
    storage.set_filename_patterns({})
    yield
    storage.set_filename_patterns({})


def write_cfg(folder: Path, settings: dict, name: str = "config.json") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(json.dumps(settings), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Configuration and Validation
# ---------------------------------------------------------------------------

def test_account_documents_dirs_reaches_paths(tmp_path, capsys):
    out = tmp_path / "out"
    docs_default = tmp_path / "WatchedDefault"
    docs_checking = tmp_path / "WatchedChecking"
    docs_card = tmp_path / "WatchedCard"

    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out),
        "documents_dir": str(docs_default),
        "account_documents_dirs": {
            "Checking 1111": str(docs_checking),
            "Credit Card 2222": str(docs_card),
        }
    }))
    assert cfg["documents_dir"] == str(docs_default)
    assert cfg["account_documents_dirs"] == {
        "Checking 1111": str(docs_checking),
        "Credit Card 2222": str(docs_card),
    }

    paths = Paths(out)
    assert paths.documents == docs_default
    assert paths.documents_for("Checking 1111") == docs_checking
    assert paths.documents_for("Credit Card 2222") == docs_card
    assert paths.documents_for("Savings 3333") == docs_default
    assert paths.documents_for(None) == docs_default
    assert paths.documents_for("") == docs_default
    assert capsys.readouterr().out == ""


def test_invalid_account_documents_dirs_entries_fall_back(tmp_path, capsys):
    out = tmp_path / "out"
    profile = tmp_path / "profile"
    profile.mkdir(parents=True)
    docs_default = tmp_path / "Default"

    # 1. Relative path
    # 2. Inside profile
    # 3. Holding output folder
    # 4. Empty/whitespace
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out),
        "profile_dir": str(profile),
        "documents_dir": str(docs_default),
        "account_documents_dirs": {
            "Rel Acc": "relative/path",
            "Prof Acc": str(profile / "sub"),
            "Out Acc": str(tmp_path),  # holds out
            "Empty Acc": "   ",
            "Good Acc": str(tmp_path / "Good"),
        }
    }))
    err = capsys.readouterr().out
    # Each refused entry is said by its place in the map, never by name.
    assert "Entry 1 of account_documents_dirs" in err
    assert "Entry 2 of account_documents_dirs" in err
    assert "Entry 3 of account_documents_dirs" in err
    assert "Entry 4 of account_documents_dirs" in err
    assert "Entry 5 of account_documents_dirs" not in err
    assert "Acc" not in err

    assert cfg["account_documents_dirs"] == {
        "Good Acc": str(tmp_path / "Good")
    }

    paths = Paths(out)
    assert paths.documents_for("Rel Acc") == docs_default
    assert paths.documents_for("Prof Acc") == docs_default
    assert paths.documents_for("Out Acc") == docs_default
    assert paths.documents_for("Good Acc") == tmp_path / "Good"


def test_server_account_documents_dirs_checks_data_folder(tmp_path, monkeypatch):
    """On PaperPull Server, entries in account_documents_dirs must be inside data folder."""
    data = tmp_path / "data"
    data.mkdir()
    install = data / "app"
    install.mkdir()
    out = data / "out"
    outside = tmp_path / "outside"

    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    monkeypatch.setenv("APPS_ROOT", str(data))
    monkeypatch.setenv("PAPERPULL_PROFILES", str(tmp_path / "profiles"))
    monkeypatch.chdir(install)

    cfg = {"output_dir": str(out), "documents_dir": str(data / "Docs"),
           "account_documents_dirs": {"Outside": str(outside)}}
    with pytest.raises(SystemExit) as stopped:
        storage.hold_to_the_server(cfg, install / "config.json")
    assert "Entry 1 of account_documents_dirs" in str(stopped.value)
    assert "Outside" not in str(stopped.value)
    assert "outside" in str(stopped.value)


# ---------------------------------------------------------------------------
# Filing folders and discovery of roots
# ---------------------------------------------------------------------------

def test_filing_folders_includes_all_account_destinations(tmp_path):
    out = tmp_path / "out"
    docs_default = tmp_path / "Default"
    docs_checking = tmp_path / "Checking"
    docs_card = tmp_path / "Card"

    storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out),
        "documents_dir": str(docs_default),
        "account_documents_dirs": {
            "Checking 1111": str(docs_checking),
            "Credit Card 2222": str(docs_card),
        }
    }))

    paths = Paths(out)
    folders = paths.filing_folders()
    # Should include out/Statements, Default/Statements, Checking/Statements, Card/Statements
    folder_paths = [Path(f) for f in folders]
    assert out / "Statements" in folder_paths
    assert docs_default / "Statements" in folder_paths
    assert docs_checking / "Statements" in folder_paths
    assert docs_card / "Statements" in folder_paths


def test_remember_documents_writes_all_account_folders(tmp_path):
    out = tmp_path / "out"
    docs_default = tmp_path / "Default"
    docs_checking = tmp_path / "Checking"

    storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out),
        "documents_dir": str(docs_default),
        "account_documents_dirs": {
            "Checking 1111": str(docs_checking),
        }
    }))

    paths = Paths(out)
    paths.remember_documents()

    remembered = json.loads(paths.documents_folders_json.read_text(encoding="utf-8"))
    assert str(docs_default) in remembered
    assert str(docs_checking) in remembered


# ---------------------------------------------------------------------------
# Move documents per account
# ---------------------------------------------------------------------------

def test_move_carries_each_account_to_its_folder(tmp_path, monkeypatch):
    office = Office(tmp_path)
    docs_checking = tmp_path / "Checking"
    docs_card = tmp_path / "Card"

    office.paths = Paths(
        office.out,
        documents_dir=str(office.docs),
        account_documents_dirs={
            ACCOUNTS[0]: str(docs_checking),
            ACCOUNTS[1]: str(docs_card),
        }
    )
    office.paths.ensure()

    first_file = office.saved(ACCOUNTS[0])
    second_file = office.saved(ACCOUNTS[1])

    moving(monkeypatch)
    code, said = office.rename()
    assert code == 0, said
    assert "Moved 2 file(s)" in said

    target_first = docs_checking / "Statements" / FIRST
    target_second = docs_card / "Statements" / SECOND

    assert target_first.is_file()
    assert target_second.is_file()
    assert not first_file.exists()
    assert not second_file.exists()

    # Index and progress updated
    rows = office.index_csv.read_all()
    rows_by_acc = {r["Account"]: r for r in rows}
    assert rows_by_acc[ACCOUNTS[0]]["PDF Full Path"] == str(target_first)
    assert rows_by_acc[ACCOUNTS[1]]["PDF Full Path"] == str(target_second)

    rec0 = office.progress.data[ACCOUNTS[0]]
    rec1 = office.progress.data[ACCOUNTS[1]]
    assert rec0["pdf_path"] == str(target_first)
    assert rec1["pdf_path"] == str(target_second)


def test_move_flat_carries_each_account_to_its_folder_without_kind(tmp_path, monkeypatch):
    """When kind_folders is false, each account moves to the root of its folder."""
    office = Office(tmp_path)
    docs_checking = tmp_path / "Checking"
    docs_card = tmp_path / "Card"

    office.paths = Paths(
        office.out,
        documents_dir=str(office.docs),
        account_documents_dirs={
            ACCOUNTS[0]: str(docs_checking),
            ACCOUNTS[1]: str(docs_card),
        },
        kind_folders=False,
    )
    office.paths.ensure()

    first_file = office.saved(ACCOUNTS[0])
    second_file = office.saved(ACCOUNTS[1])

    moving(monkeypatch)
    code, said = office.rename()
    assert code == 0, said
    assert "Moved 2 file(s)" in said

    target_first = docs_checking / FIRST
    target_second = docs_card / SECOND

    assert target_first.is_file()
    assert target_second.is_file()
    assert not first_file.exists()
    assert not second_file.exists()

    # Verify tracked in flat filed records
    assert office.paths.filed_here(target_first)
    assert office.paths.filed_here(target_second)


# ---------------------------------------------------------------------------
# Diagnostic: Warning when account map entry matched no listed accounts
# ---------------------------------------------------------------------------

def test_unmatched_account_warning(tmp_path, capsys):
    """Said by the listing every app reads its list whole through."""
    from paperpull_core import listing
    out = tmp_path / "out"
    storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out),
        "documents_dir": str(tmp_path / "Default"),
        "account_documents_dirs": {
            "Credit Card ...1111": str(tmp_path / "Card1"),
            "Old Loan ...9999": str(tmp_path / "Loan"),
        }
    }))

    class App:
        paths = Paths(out)
        discovery = storage.JsonStore(out / "discovery.json")
        args = None
    App.paths.ensure()
    App.discovery.load()
    for n, account in enumerate(["Credit Card ...1111", "Checking ...2222"]):
        App.discovery.update("k%d" % n, {"account": account}, save=False)
    listing.read_whole(App)
    said = " ".join(capsys.readouterr().out.split())
    assert "1 of the 2 folders in account_documents_dirs name no account Testco has listed" \
        in said, said
    assert "Old Loan" not in said


# ---------------------------------------------------------------------------
# Additional Edge Cases: Tilde expansion, partial mapping, shared dirs, non-dict
# ---------------------------------------------------------------------------

def test_account_documents_dirs_expands_tilde_home_folder(tmp_path):
    out = tmp_path / "out"
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out),
        "documents_dir": str(tmp_path / "Default"),
        "account_documents_dirs": {
            "Card": "~/CardDocsTestFolder",
        }
    }))
    expected = Path.home() / "CardDocsTestFolder"
    assert cfg["account_documents_dirs"]["Card"] == str(expected)
    paths = Paths(out)
    assert paths.documents_for("Card") == expected


def test_account_documents_dirs_not_a_dict_falls_back(tmp_path, capsys):
    out = tmp_path / "out"
    docs_default = tmp_path / "Default"
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out),
        "documents_dir": str(docs_default),
        "account_documents_dirs": ["not", "a", "dict"],
    }))
    err = capsys.readouterr().out
    assert "The account documents folders in config.json are not used, since they are not a mapping" in err
    assert "account_documents_dirs" not in cfg
    paths = Paths(out)
    assert paths.documents_for("Checking 1111") == docs_default


def test_move_with_partial_mapping_falls_back_to_default_documents_dir(tmp_path, monkeypatch):
    """When only some accounts are mapped in account_documents_dirs, unmapped accounts
    move to documents_dir."""
    office = Office(tmp_path)
    docs_checking = tmp_path / "Checking"

    # Only ACCOUNTS[0] is mapped, ACCOUNTS[1] falls back to office.docs
    office.paths = Paths(
        office.out,
        documents_dir=str(office.docs),
        account_documents_dirs={
            ACCOUNTS[0]: str(docs_checking),
        }
    )
    office.paths.ensure()

    first_file = office.saved(ACCOUNTS[0])
    second_file = office.saved(ACCOUNTS[1])

    moving(monkeypatch)
    code, said = office.rename()
    assert code == 0, said
    assert "Moved 2 file(s)" in said

    target_first = docs_checking / "Statements" / FIRST
    target_second = office.docs / "Statements" / SECOND

    assert target_first.is_file()
    assert target_second.is_file()
    assert not first_file.exists()
    assert not second_file.exists()

    rec0 = office.progress.data[ACCOUNTS[0]]
    rec1 = office.progress.data[ACCOUNTS[1]]
    assert rec0["pdf_path"] == str(target_first)
    assert rec1["pdf_path"] == str(target_second)


def test_multiple_accounts_share_same_account_documents_dir(tmp_path, monkeypatch):
    """Multiple accounts can map to the same custom folder without duplicate tracking."""
    office = Office(tmp_path)
    shared_docs = tmp_path / "SharedCards"

    office.paths = Paths(
        office.out,
        documents_dir=str(office.docs),
        account_documents_dirs={
            ACCOUNTS[0]: str(shared_docs),
            ACCOUNTS[1]: str(shared_docs),
        }
    )
    office.paths.ensure()

    office.saved(ACCOUNTS[0])
    office.saved(ACCOUNTS[1])

    moving(monkeypatch)
    code, said = office.rename()
    assert code == 0, said
    assert "Moved 2 file(s)" in said

    target_first = shared_docs / "Statements" / FIRST
    target_second = shared_docs / "Statements" / SECOND

    assert target_first.is_file()
    assert target_second.is_file()

    # Verify no duplicates in documents-folders.json
    office.paths.remember_documents()
    remembered = json.loads(office.paths.documents_folders_json.read_text(encoding="utf-8"))
    assert remembered.count(str(shared_docs)) == 1


def test_account_documents_dirs_whitespace_trimmed(tmp_path):
    """Account keys and folder paths with extra whitespace are cleaned."""
    out = tmp_path / "out"
    docs_card = tmp_path / "Card"
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out),
        "documents_dir": str(tmp_path / "Default"),
        "account_documents_dirs": {
            "  Card 1234  ": f"  {docs_card}  ",
        }
    }))
    assert "Card 1234" in cfg["account_documents_dirs"]
    assert cfg["account_documents_dirs"]["Card 1234"] == str(docs_card)
    paths = Paths(out)
    assert paths.documents_for("Card 1234") == docs_card




# ---------------------------------------------------------------------------
# Finished on our side (review of #261)
# ---------------------------------------------------------------------------
# With no account_documents_dirs the Move does what it did before the map
# existed, for every app. Each layout below is what the Move of the release
# before #261 left, measured on that code.

NO_MAP = {
    "kind_A": ([("A", True, (0, 1))],
               ["A/Statements/" + SECOND, "A/Statements/" + FIRST]),
    "flat_A": ([("A", False, (0, 1))], ["A/" + SECOND, "A/" + FIRST]),
    "flat_A_cleared": ([("A", False, (0,)), ("", True, ())], ["A/" + FIRST]),
    "flat_A_kind_B": ([("A", False, (0,)), ("B", True, ())], ["A/" + FIRST]),
    "kind_A_flat_B": ([("A", True, (0,)), ("B", False, (1,))], ["B/" + SECOND, "B/" + FIRST]),
    "kind_A_cleared": ([("A", True, (0, 1)), ("", True, ())],
                       ["out/Statements/" + SECOND, "out/Statements/" + FIRST]),
    "flat_A_flat_B": ([("A", False, (0,)), ("B", False, (1,))], ["B/" + SECOND, "B/" + FIRST]),
    "kind_A_kind_B_cleared": ([("A", True, (0,)), ("B", True, (1,)), ("", True, ())],
                              ["out/Statements/" + SECOND, "out/Statements/" + FIRST]),
    "flat_A_twice": ([("A", False, (0,)), ("A", False, (1,))], ["A/" + SECOND, "A/" + FIRST]),
    "flat_A_kind_A": ([("A", False, (0, 1)), ("A", True, ())], ["A/" + SECOND, "A/" + FIRST]),
    "kind_A_flat_A": ([("A", True, (0,)), ("A", False, (1,))], ["A/" + SECOND, "A/" + FIRST]),
    "out_then_flat_A": ([("", True, (0,)), ("A", False, (1,))], ["A/" + SECOND, "A/" + FIRST]),
}


def _steps(tmp_path, monkeypatch, steps, plans=None):
    """Each step sets the documents folder ("" for none) and kind_folders,
    saves statements of the accounts named, and runs the Move. `plans`
    gathers the move plan each Move hands renaming.plan."""
    office = Office(tmp_path)
    moving(monkeypatch)
    if plans is not None:
        real = renaming.plan

        def plan(*a, **kw):
            # The plan before, and the folders asked of it, as they are when
            # the Move plans, before it writes down where it moved anything.
            paths = office.paths
            homes = [Path(f) for f in paths.filing_folders()] + [
                paths.root, paths.documents, *paths.documents_roots(),
                tmp_path / "Elsewhere" / "Statements"]
            plans.append((kw.get("moved_to"), _plan_before(paths), homes))
            return real(*a, **kw)
        monkeypatch.setattr(renaming, "plan", plan)
    for n, (docs, kind, saves) in enumerate(steps):
        office.paths = Paths(office.out, documents_dir=str(tmp_path / docs) if docs else "",
                             kind_folders=kind)
        office.paths.ensure()
        for i in saves:
            office.saved(ACCOUNTS[i] + (" %d" % n if n else ""))
        code, said = office.rename()
        assert code == 0, said
    return office


@pytest.mark.parametrize("name", sorted(NO_MAP))
def test_with_no_map_the_move_leaves_each_document_where_it_did_before(
        tmp_path, monkeypatch, name):
    steps, layout = NO_MAP[name]
    office = _steps(tmp_path, monkeypatch, steps)
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*.pdf")) \
        == sorted(layout)
    rows = office.index_csv.read_all()
    assert sorted(Path(r["PDF Full Path"]).relative_to(tmp_path).as_posix() for r in rows) \
        == sorted(layout)


def _plan_before(paths):
    """The move plan of the release before #261, a folder's place by
    documents_moves alone, whoever's document it holds."""
    earlier = {Path(old).resolve(): Path(new) for old, new in paths.documents_moves().items()}
    return lambda home: earlier.get(Path(home).resolve())


@pytest.mark.parametrize("name", sorted(NO_MAP))
def test_with_no_map_the_move_plan_is_the_one_before_for_every_folder_and_account(
        tmp_path, monkeypatch, name):
    plans = []
    _steps(tmp_path, monkeypatch, NO_MAP[name][0], plans=plans)
    rows = [{"Account": a, "PDF Full Path": ""} for a in ("", *ACCOUNTS, "Unknown 0000")]
    assert plans
    for moved_to, before, homes in plans:
        assert moved_to is not None
        for home in homes:
            for row in rows:
                assert moved_to(home, row) == before(home), (home, row)


def test_a_folder_named_like_a_kind_folder_elsewhere_is_not_moved(tmp_path, monkeypatch):
    """A folder is matched by where it is, never by its name alone."""
    plans = []
    office = Office(tmp_path)
    office.paths = Paths(office.out, documents_dir=str(office.docs),
                         account_documents_dirs={ACCOUNTS[0]: str(tmp_path / "Card")})
    office.paths.ensure()
    office.saved(ACCOUNTS[0])
    moving(monkeypatch)
    real = renaming.plan

    def plan(*a, **kw):
        plans.append(kw.get("moved_to"))
        return real(*a, **kw)
    monkeypatch.setattr(renaming, "plan", plan)
    office.rename()
    stray = tmp_path / "Elsewhere" / "Statements"
    assert plans[0](stray, {"Account": ACCOUNTS[0]}) is None


def test_a_type_error_inside_the_move_plan_is_not_hidden(tmp_path):
    calls = []

    def moved_to(home, row=None):
        calls.append(row)
        raise TypeError("a fault inside the plan")
    rows = [{"PDF Full Path": str(tmp_path / "x.pdf"), "PDF Filename": "x.pdf"}]
    (tmp_path / "x.pdf").write_bytes(b"%PDF")
    with pytest.raises(TypeError):
        renaming.plan(rows, lambda r: "y.pdf", folders=[tmp_path], moved_to=moved_to)
    assert len(calls) == 1


def test_taking_an_entry_out_brings_its_documents_back(tmp_path, monkeypatch):
    office = Office(tmp_path)
    card = tmp_path / "Card"
    office.paths = Paths(office.out, documents_dir=str(office.docs),
                         account_documents_dirs={ACCOUNTS[0]: str(card)})
    office.paths.ensure()
    office.saved(ACCOUNTS[0])
    moving(monkeypatch)
    code, said = office.rename()
    assert (card / "Statements" / FIRST).is_file(), said
    office.paths = Paths(office.out, documents_dir=str(office.docs), account_documents_dirs={})
    code, said = office.rename()
    assert (office.docs / "Statements" / FIRST).is_file(), said
    office.follows()


def test_a_second_move_with_a_map_moves_nothing(tmp_path, monkeypatch):
    office = Office(tmp_path)
    office.paths = Paths(office.out, documents_dir=str(office.docs),
                         account_documents_dirs={ACCOUNTS[0]: str(tmp_path / "Card")})
    office.paths.ensure()
    for account in ACCOUNTS:
        office.saved(account)
    moving(monkeypatch)
    code, said = office.rename()
    assert "Moved 2 file(s)" in said
    code, said = office.rename()
    assert code == 0 and "Moved" not in said, said
    office.follows()


def test_the_move_of_new_documents_takes_each_to_its_accounts_folder(tmp_path, monkeypatch):
    office = Office(tmp_path)
    card = tmp_path / "Card"
    office.paths = Paths(office.out, documents_dir=str(office.docs),
                         account_documents_dirs={ACCOUNTS[0]: str(card)})
    office.paths.ensure()
    old = office.saved(ACCOUNTS[1])
    new = office.saved(ACCOUNTS[0])
    (office.out / "new-this-run.txt").write_text(str(new) + "\n", encoding="utf-8")
    monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, "new")
    code, said = office.rename()
    assert code == 0, said
    assert (card / "Statements" / new.name).is_file(), said
    assert old.is_file(), "only what the run saved moves"


def test_a_map_with_no_documents_folder_is_not_used_and_says_so(tmp_path, capsys):
    out = tmp_path / "out"
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out),
        "account_documents_dirs": {"Card 1234": str(tmp_path / "Card")}}))
    said = capsys.readouterr().out
    assert "account_documents_dirs" in said and "documents_dir" in said, said
    assert "Card 1234" not in said
    assert not cfg.get("account_documents_dirs")
    assert Paths(out).documents_for("Card 1234") == out


@pytest.mark.parametrize("where", ["inside the documents folder", "around the documents folder",
                                   "inside another entry", "the output folder unfiled"])
def test_an_entry_in_or_around_another_documents_folder_is_not_used(tmp_path, capsys, where):
    out = tmp_path / "out"
    docs = tmp_path / "Docs"
    settings = {"output_dir": str(out), "documents_dir": str(docs)}
    entries = {"inside the documents folder": {"Card 1234": str(docs / "Cards")},
               # Around the documents folder, not the output folder.
               "around the documents folder": {"Card 1234": str(tmp_path / "Watched")},
               "inside another entry": {"Card 1234": str(tmp_path / "Cards"),
                                        "Loan 5678": str(tmp_path / "Cards" / "Loans")},
               "the output folder unfiled": {"Card 1234": str(out)}}[where]
    if where == "the output folder unfiled":
        settings.update(kind_folders=False, filename_pattern="{date} {summary} {kind}")
    if where == "around the documents folder":
        settings["documents_dir"] = str(tmp_path / "Watched" / "Docs")
    cfg = storage.load_config(write_cfg(tmp_path / "app", dict(settings,
                                                               account_documents_dirs=entries)))
    said = capsys.readouterr().out
    assert "is not used" in said, said
    assert "Card 1234" not in said and "Loan 5678" not in said
    kept = cfg["account_documents_dirs"]
    if where == "inside another entry":
        assert kept == {"Card 1234": str(tmp_path / "Cards")}
    else:
        assert kept == {}


def test_two_accounts_may_share_one_entry_folder(tmp_path, capsys):
    out = tmp_path / "out"
    cards = tmp_path / "Cards"
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out), "documents_dir": str(tmp_path / "Docs"),
        "account_documents_dirs": {"Card 1234": str(cards), "Card 5678": str(cards)}}))
    assert capsys.readouterr().out == ""
    assert cfg["account_documents_dirs"] == {"Card 1234": str(cards), "Card 5678": str(cards)}


def test_a_refused_entry_is_named_by_its_place_not_by_the_account(tmp_path, capsys):
    out = tmp_path / "out"
    storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out), "documents_dir": str(tmp_path / "Docs"),
        "account_documents_dirs": {"Good 1111": str(tmp_path / "Good"),
                                   "Blue Card 2222": "relative/path"}}))
    said = capsys.readouterr().out
    assert "Blue Card" not in said and "2222" not in said, said
    assert "Entry 2 of account_documents_dirs" in said, said


def test_on_the_server_a_refused_entry_is_named_by_its_place(tmp_path, monkeypatch):
    data = tmp_path / "data"
    install = data / "app"
    install.mkdir(parents=True)
    monkeypatch.setenv("PAPERPULL_SERVER", "1")
    monkeypatch.setenv("APPS_ROOT", str(data))
    monkeypatch.setenv("PAPERPULL_PROFILES", str(tmp_path / "profiles"))
    monkeypatch.chdir(install)
    cfg = {"output_dir": str(data / "out"), "documents_dir": str(data / "Docs"),
           "account_documents_dirs": {"Blue Card 2222": str(tmp_path / "outside")}}
    with pytest.raises(SystemExit) as stopped:
        storage.hold_to_the_server(cfg, install / "config.json")
    assert "Blue Card" not in str(stopped.value)
    assert "Entry 1 of account_documents_dirs" in str(stopped.value)


def test_an_entry_that_is_a_link_around_the_output_folder_is_not_used(tmp_path, capsys):
    out = tmp_path / "out"
    out.mkdir()
    link = tmp_path / "Link"
    try:
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(tmp_path), str(link))
        else:
            os.symlink(str(tmp_path), str(link), target_is_directory=True)
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("this computer makes no folder links for a test")
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out), "documents_dir": str(tmp_path / "Docs"),
        "account_documents_dirs": {"Card 1234": str(link)}}))
    assert "is not used" in capsys.readouterr().out
    assert cfg["account_documents_dirs"] == {}


# -- the notice that an entry matched no account --------------------------------------

class _Listed:
    """Enough of an app for listing.read_whole, its folders the core's own
    Paths and its discovery a real file."""

    def __init__(self, tmp_path, accounts, mapped):
        self.paths = Paths(tmp_path / "out", documents_dir=str(tmp_path / "Docs"),
                           account_documents_dirs={a: str(tmp_path / "Card") for a in mapped})
        self.paths.ensure()
        self.discovery = storage.JsonStore(self.paths.discovery_json)
        self.discovery.load()
        for n, account in enumerate(accounts):
            self.discovery.update("k%d" % n, {"account": account, "date": DATE}, save=False)
        self.args = None


def test_a_listing_read_whole_says_when_an_entry_matched_no_account(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234", "Old Loan 9999"])
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    assert "1 of the 2 folders in account_documents_dirs" in said, said
    assert "renamed" in said
    assert "Old Loan" not in said and "9999" not in said


@pytest.mark.parametrize("mapped", [[], ["Card 1234"]])
def test_a_listing_says_nothing_when_every_entry_matched_or_there_is_no_map(
        tmp_path, capsys, mapped):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], mapped)
    listing.read_whole(app)
    assert "account_documents_dirs" not in capsys.readouterr().out


# -- what travels and what a second person gets ------------------------------------------

def _tool(name: str):
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "tools" / ("%s.py" % name)
    spec = importlib.util.spec_from_file_location("tool_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_account_map_never_travels_to_another_computer(tmp_path):
    migrate = _tool("migrate")
    install = tmp_path / "Testco Statements"
    write_cfg(install, {"account_documents_dirs": {}, "owner": ""}, "config.example.json")
    assert "account_documents_dirs" not in migrate.settings_allowed(install)
    assert migrate.settings_to_apply(
        install, {}, {"account_documents_dirs": {"Card 1234": str(tmp_path / "x")}}) == {}


def test_a_second_person_starts_with_no_account_map(tmp_path):
    add_account = _tool("add_account")
    install = tmp_path / "Testco Statements"
    write_cfg(install, {"output_dir": ".", "documents_dir": str(tmp_path / "First Docs"),
                        "account_documents_dirs": {"Card 1234": str(tmp_path / "First Cards")},
                        "owner": "First"})
    made = add_account.make_config(install, "spouse")
    cfg = json.loads(made.read_text(encoding="utf-8"))
    assert "account_documents_dirs" not in cfg


# -- a link to the output folder, and one name typed two ways (recheck of #261) ------

def _link(link: Path, target: Path, kind: str) -> None:
    """A junction on Windows or a symlink, or a skip where this computer
    makes neither for a test."""
    target.mkdir(parents=True, exist_ok=True)
    try:
        if kind == "junction":
            if sys.platform != "win32":
                pytest.skip("a junction is a Windows folder link")
            import _winapi
            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(str(target), str(link), target_is_directory=True)
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("this computer makes no %s for a test" % kind)


@pytest.mark.parametrize("kind", ["junction", "symlink"])
def test_an_entry_linked_to_the_output_folder_without_kind_folders_is_not_used(
        tmp_path, capsys, kind):
    out = tmp_path / "out"
    link = tmp_path / "Link"
    _link(link, out, kind)
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out), "documents_dir": str(tmp_path / "Docs"),
        "kind_folders": False, "filename_pattern": "{date} {summary} {kind}",
        "account_documents_dirs": {"Card 1234": str(link)}}))
    said = capsys.readouterr().out
    assert "is not used" in said and "output folder" in said, said
    assert cfg["account_documents_dirs"] == {}


@pytest.mark.parametrize("kind", ["junction", "symlink"])
def test_a_documents_folder_linked_to_the_output_folder_without_kind_folders_stops(
        tmp_path, kind):
    out = tmp_path / "out"
    link = tmp_path / "Link"
    _link(link, out, kind)
    with pytest.raises(SystemExit) as stopped:
        storage.load_config(write_cfg(tmp_path / "app", {
            "output_dir": str(out), "documents_dir": str(link), "kind_folders": False,
            "filename_pattern": "{date} {summary} {kind}"}))
    assert "names no folder of its own" in str(stopped.value)


@pytest.mark.parametrize("kind", ["junction", "symlink"])
def test_a_documents_folder_linked_elsewhere_without_kind_folders_is_still_taken(
        tmp_path, kind):
    """The control. A link to a folder of its own is a documents folder of
    its own, as before."""
    out = tmp_path / "out"
    link = tmp_path / "Link"
    _link(link, tmp_path / "Elsewhere", kind)
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out), "documents_dir": str(link), "kind_folders": False,
        "filename_pattern": "{date} {summary} {kind}"}))
    assert cfg["documents_dir"] == str(link)


def test_one_account_name_typed_two_ways_is_one_entry(tmp_path, monkeypatch, capsys):
    import unicodedata
    composed = unicodedata.normalize("NFC", "Café Card 1234")
    decomposed = unicodedata.normalize("NFD", composed)
    assert composed != decomposed
    out = tmp_path / "out"
    cfg = storage.load_config(write_cfg(tmp_path / "app", {
        "output_dir": str(out), "documents_dir": str(tmp_path / "Docs"),
        "account_documents_dirs": {decomposed: str(tmp_path / "Cards")}}))
    assert list(cfg["account_documents_dirs"]) == [composed]
    paths = Paths(out)
    assert paths.documents_for(composed) == tmp_path / "Cards"
    assert paths.documents_for(decomposed) == tmp_path / "Cards"
    # The listing and the Move read the name either way too.
    assert storage.unmatched_account_folders(paths, [{"account": composed}]) == (0, 1)
    office = Office(tmp_path)
    office.paths = Paths(office.out, documents_dir=str(office.docs),
                         account_documents_dirs={decomposed: str(tmp_path / "Cards")})
    office.paths.ensure()
    office.saved(composed)
    moving(monkeypatch)
    code, said = office.rename()
    assert (tmp_path / "Cards" / "Statements" / FIRST).is_file(), said


# -- an account renamed after its documents were saved under the old name (#201) ------

def test_renamed_account_is_caught_even_when_old_records_stay_in_discovery(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    # Next run: site renamed "Card 1234" to "Sapphire 1234". Old record "k0" stays
    # in discovery.json, while this listing only touches "k1" and the new record "k2".
    listing.started(app)
    assert app.discovery.get("k1") is not None
    app.discovery.update("k2", {"account": "Sapphire 1234", "date": DATE}, save=False)
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    assert "The folder in account_documents_dirs names no account" in said, said
    assert "renamed" in said
    assert "Card 1234" not in said and "Sapphire" not in said


def test_unrenamed_account_with_only_saved_records_is_not_flagged(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    listing.started(app)
    assert app.discovery.get("k0") is not None
    assert app.discovery.get("k1") is not None
    listing.read_whole(app)
    assert "account_documents_dirs" not in capsys.readouterr().out


def test_retiring_an_unlisted_record_does_not_mask_a_renamed_account(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    listing.started(app)
    assert app.discovery.get("k1") is not None
    app.discovery.update("k2", {"account": "Sapphire 1234", "date": DATE}, save=False)
    # State-only update on an unlisted record (e.g. No Longer Listed) must not count as seen.
    app.discovery.update("k0", {"state": "No Longer Listed"}, save=False)
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    assert "The folder in account_documents_dirs names no account" in said, said


@pytest.mark.parametrize("args", [
    SimpleNamespace(year=2026),
    SimpleNamespace(start_date="2026-11-01"),
    SimpleNamespace(end_date="2026-10-01"),
    SimpleNamespace(type="Tax Document"),
    SimpleNamespace(account="5678"),
])
def test_scoped_listing_does_not_flag_an_account_absent_from_the_slice(tmp_path, capsys, args):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    app.args = args
    listing.started(app)
    assert app.discovery.get("k1") is not None
    listing.read_whole(app)
    assert "account_documents_dirs" not in capsys.readouterr().out


def test_listing_seen_resets_between_runs(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    # Run 1: both accounts listed -> no notice.
    listing.started(app)
    assert app.discovery.get("k0") is not None
    assert app.discovery.get("k1") is not None
    listing.read_whole(app)
    assert "account_documents_dirs" not in capsys.readouterr().out
    # Run 2: "Card 1234" renamed -> notice fires.
    listing.started(app)
    assert app.discovery.get("k1") is not None
    app.discovery.update("k2", {"account": "Sapphire 1234", "date": DATE}, save=False)
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    assert "The folder in account_documents_dirs names no account" in said, said


# A false word that an account was renamed could lead someone to take away the
# folder of an account that is still listed, so each way a listing touches a
# record it lists counts, and a listing that touched none says what it said
# before (review of #280).

def test_a_known_record_the_listing_refreshes_without_its_account_is_listed(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    listing.started(app)
    assert app.discovery.get("k1") is not None
    # The row of a statement already known, its link refreshed, as several
    # apps do, with no account in what is written.
    app.discovery.update("k0", {"href": "https://example.test/s/1"}, save=False)
    listing.read_whole(app)
    assert "account_documents_dirs" not in capsys.readouterr().out


@pytest.mark.parametrize("stored", [["Card 1234", "Checking 5678"], []])
def test_a_listing_that_touched_no_account_compares_with_every_record(tmp_path, capsys, stored):
    from paperpull_core import listing
    app = _Listed(tmp_path, stored, ["Card 1234"])
    listing.started(app)
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    if stored:
        assert "account_documents_dirs" not in said, said
    else:
        assert "The folder in account_documents_dirs names no account" in said, said


def test_a_record_retired_after_it_was_looked_up_does_not_mask_a_rename(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    listing.started(app)
    assert app.discovery.get("k1") is not None
    app.discovery.update("k2", {"account": "Sapphire 1234", "date": DATE}, save=False)
    # A sweep over every record, as Anthem's retires the rows it no longer
    # lists, reads each before it marks it.
    for key in list(app.discovery.data):
        if app.discovery.get(key) is not None and key == "k0":
            app.discovery.update(key, {"state": "No Longer Listed"}, save=False)
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    assert "The folder in account_documents_dirs names no account" in said, said


def test_a_record_retired_by_an_earlier_run_and_listed_again_is_listed(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    app.discovery.update("k0", {"state": "No Longer Listed"}, save=False)
    listing.started(app)
    assert app.discovery.get("k0") is not None
    assert app.discovery.get("k1") is not None
    listing.read_whole(app)
    assert "account_documents_dirs" not in capsys.readouterr().out


def test_a_record_retired_and_then_listed_again_in_one_listing_is_listed(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    listing.started(app)
    app.discovery.update("k0", {"state": "No Longer Listed"}, save=False)
    app.discovery.update("k0", {"state": "Discovered"}, save=False)
    assert app.discovery.get("k1") is not None
    listing.read_whole(app)
    assert "account_documents_dirs" not in capsys.readouterr().out


def test_a_listing_that_stopped_leaves_nothing_for_the_next(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    listing.started(app)
    assert app.discovery.get("k0") is not None
    # It stopped here, read_whole never came. The next listing starts afresh.
    listing.started(app)
    assert app.discovery.get("k1") is not None
    app.discovery.update("k2", {"account": "Sapphire 1234", "date": DATE}, save=False)
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    assert "The folder in account_documents_dirs names no account" in said, said


def test_a_record_the_listing_takes_away_is_not_listed(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    listing.started(app)
    assert app.discovery.get("k0") is not None
    assert app.discovery.get("k1") is not None
    app.discovery.update("k2", {"account": "Sapphire 1234", "date": DATE}, save=False)
    # Set aside as a leftover, as Golden 1 and Meijer take records away.
    del app.discovery.data["k0"]
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    assert "The folder in account_documents_dirs names no account" in said, said


def test_a_listing_of_some_accounts_by_config_compares_with_every_record(tmp_path, capsys):
    # Wells Fargo's only_accounts lists the accounts it names alone (#221).
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    app.config = {"only_accounts": ["5678"]}
    listing.started(app)
    assert app.discovery.get("k1") is not None
    listing.read_whole(app)
    assert "account_documents_dirs" not in capsys.readouterr().out


@pytest.mark.parametrize("config, record", [
    # Only yearly forms, the last before the floor the config sets.
    ({"default_start_date": "2026-06-01"}, {"date": "2026-01-31", "category": "Tax Document"}),
    # Only statements, saved before the config came to want tax forms alone.
    ({"document_types": ["Tax Document"]}, {"date": DATE, "category": "Statement"}),
])
def test_an_account_whose_records_the_config_leaves_out_is_not_flagged(
        tmp_path, capsys, config, record):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Checking 5678"], ["Savings 4321"])
    app.discovery.update("k9", dict(record, account="Savings 4321"), save=False)
    app.config = config
    listing.started(app)
    assert app.discovery.get("k0") is not None
    listing.read_whole(app)
    assert "account_documents_dirs" not in capsys.readouterr().out


def test_a_renamed_account_with_records_the_config_still_wants_is_caught(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Checking 5678"], ["Savings 4321"])
    app.discovery.update("k8", {"account": "Savings 4321", "date": "2026-01-31",
                                "category": "Tax Document"}, save=False)
    app.discovery.update("k9", {"account": "Savings 4321", "date": "2026-07-31",
                                "category": "Tax Document"}, save=False)
    app.config = {"default_start_date": "2026-06-01", "document_types": ["Tax Document"]}
    listing.started(app)
    assert app.discovery.get("k0") is not None
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    assert "The folder in account_documents_dirs names no account" in said, said


def test_the_notice_says_a_closed_account_may_be_the_reason(tmp_path, capsys):
    from paperpull_core import listing
    app = _Listed(tmp_path, ["Card 1234", "Checking 5678"], ["Card 1234"])
    listing.started(app)
    assert app.discovery.get("k1") is not None
    listing.read_whole(app)
    said = " ".join(capsys.readouterr().out.split())
    assert "The folder in account_documents_dirs names no account" in said, said
    assert "closed" in said and "can stay" in said, said


def test_the_tracking_changes_nothing_get_and_update_answer_or_keep(tmp_path):
    plain = storage.JsonStore(tmp_path / "a.json")
    tracked = storage.JsonStore(tmp_path / "b.json")
    tracked.start_listing()
    for store in (plain, tracked):
        store.update("k0", {"account": "Card 1234", "date": DATE}, save=False)
        store.update("k0", {"href": "x"}, save=False)
        assert store.get("k0")["account"] == "Card 1234"
        assert store.get("missing") is None
    strip = lambda d: {k: {f: v for f, v in r.items() if f != "updated_at"} for k, r in d.items()}
    assert strip(plain.data) == strip(tracked.data)
    assert tracked.finish_listing() == {"Card 1234"}
    assert tracked.finish_listing() is None

