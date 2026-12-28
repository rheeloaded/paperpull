"""Rename and Move edge cases of ING's home account folder (#410).

Each needs an unusual setup, found in the reviews of #397 and #376. The runs
go through the app's main against the stand-in tab of test_account_tabs.py.
Every name, subject and date here is invented.
"""
import csv
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import ing_docs as docs
from paperpull_core import renaming

from test_a_run_against_the_postfach import pdf_of, statement, whose
from test_account_tabs import LEO, MIA, OWN, home, three_accounts  # noqa: F401

YEARLY = "{year}/{date} {summary}"


def one_statement(home, **config):
    """The home account alone, with one statement downloaded."""
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(**config)
    code, said = home.run_all()
    assert code == 0 and sorted(home.files().values()) == ["O1"], said


def hand_saved(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    manual = folder / "manual.pdf"
    manual.write_bytes(pdf_of("manual"))
    return manual


def move(home, monkeypatch, *flags):
    with monkeypatch.context() as m:
        m.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")
        return home.run("--rename", *(flags or ("--apply",)))


def held_in(folder: Path) -> dict:
    return {p.relative_to(folder).as_posix(): whose(p.read_bytes())
            for p in sorted(folder.rglob("*.pdf"))}


def index_names_every_file(home, *folders):
    with (home.out / "ING Document Index.csv").open(encoding="utf-8-sig", newline="") as f:
        named = {Path(row["PDF Full Path"]) for row in csv.DictReader(f)}
    there = {p for folder in folders for p in folder.rglob("*.pdf") if p.name != "manual.pdf"}
    assert named == there


# -- 1, the setting cleared after a Rename ------------------------------------------------------

@pytest.mark.parametrize("renamed_before_this_version", [False, True])
def test_a_folder_rename_filed_the_home_account_in_is_checked_after_the_setting_is_cleared(
        home, monkeypatch, renamed_before_this_version):
    one_statement(home)
    home.configure(home_account_folder="Family")
    assert home.run("--rename", "--apply")[0] == 0
    if renamed_before_this_version:
        # The record as an earlier version's Rename left it. The next Rename,
        # which has nothing to rename, writes the folder down.
        for name in ("progress.json", "discovery.json"):
            records = home.store(name)
            for record in records.values():
                record["account_folder"] = ""
            (home.out / name).write_text(json.dumps(records), encoding="utf-8")
        assert home.run("--rename", "--apply")[0] == 0
    before, held = home.files(), home.held()
    assert all("/Family/" in p for p in before)
    target = home.out.parent / "Documents"
    manual = hand_saved(target / "Kontoauszuege" / "Family")
    home.configure(home_account_folder="", documents_dir=str(target))
    code, said = move(home, monkeypatch)
    assert code != 0 and "destination folder could not be used" in said
    assert home.files() == before and home.held() == held
    assert held_in(target) == {"Kontoauszuege/Family/manual.pdf": "manual"}
    # With the other account's PDF out of the way the Move goes on.
    manual.rename(home.out.parent / "elsewhere.pdf")
    assert move(home, monkeypatch)[0] == 0
    assert list(held_in(target).values()) == ["O1"] and not home.files()


def test_a_rename_preview_or_one_that_stops_writes_no_folder_down(home, monkeypatch):
    one_statement(home)
    home.configure(home_account_folder="Family")
    before = (home.out / "progress.json").read_bytes()
    assert home.run("--rename")[0] == 0
    with monkeypatch.context() as m:
        m.setattr(renaming, "free_to_write", lambda path, **kw: False)
        assert home.run("--rename", "--apply")[0] == 1
    assert (home.out / "progress.json").read_bytes() == before


# -- 2, no room in the year folder --------------------------------------------------------------

@pytest.mark.parametrize("setting", ["", OWN])
def test_a_statement_moves_to_the_kind_folder_when_its_year_folder_has_no_room(
        home, monkeypatch, setting):
    one_statement(home, filename_pattern=YEARLY)
    target = home.out.parent / ("Documents" + "x" * 40)
    kind = target / "Kontoauszuege"
    home.configure(home_account_folder=setting, documents_dir=str(target),
                   max_path_length=len(str(kind / "2026")) + 12)
    code, said = move(home, monkeypatch)
    assert code == 0 and not home.files(), said
    assert [p.parent for p in target.rglob("*.pdf")] == [kind]
    index_names_every_file(home, target)


def test_a_statement_in_a_named_home_folder_never_moves_to_the_kind_folder_instead(
        home, monkeypatch):
    one_statement(home, home_account_folder="Family")
    before = home.files()
    target = home.out.parent / ("Documents" + "x" * 40)
    home.configure(home_account_folder="", documents_dir=str(target),
                   max_path_length=len(str(target / "Kontoauszuege" / "Family")) + 12)
    code, said = move(home, monkeypatch)
    assert code != 0 and home.files() == before and not held_in(target), said


def test_a_childs_statement_never_moves_to_the_kind_folder_instead(home, monkeypatch):
    three_accounts(home)
    assert home.run_all()[0] == 0
    target = home.out.parent / ("Documents" + "x" * 40)
    home.configure(documents_dir=str(target),
                   max_path_length=len(str(target / "Kontoauszuege" / MIA)) + 12)
    assert move(home, monkeypatch)[0] != 0
    assert not {"M1", "M2", "L1", "L2"} & set(held_in(target).values())


# -- 3, a year folder with the setting on -------------------------------------------------------

def test_a_hand_saved_pdf_in_a_year_folder_does_not_block_a_move_with_the_setting_on(
        home, monkeypatch):
    one_statement(home, filename_pattern=YEARLY)
    name = Path(next(iter(home.files()))).name
    target = home.out.parent / "Documents"
    manual = hand_saved(target / "Kontoauszuege" / "2026")
    manual = manual.rename(manual.with_name(name))
    kept = manual.read_bytes()
    home.configure(home_account_folder=OWN, documents_dir=str(target))
    code, said = move(home, monkeypatch)
    assert code == 0 and not home.files(), said
    assert manual.read_bytes() == kept
    assert sorted(held_in(target).values()) == ["O1", "manual"]


@pytest.mark.parametrize("pattern", ["", YEARLY])
def test_a_home_folder_no_record_names_is_checked_after_the_setting_names_another(
        home, monkeypatch, pattern):
    """As an earlier version's Rename left it, with the name written nowhere."""
    config = {"filename_pattern": pattern} if pattern else {}
    one_statement(home, **config)
    home.configure(home_account_folder="Family")
    assert home.run("--rename", "--apply")[0] == 0
    for name in ("progress.json", "discovery.json"):
        records = home.store(name)
        for record in records.values():
            record["account_folder"] = ""
        (home.out / name).write_text(json.dumps(records), encoding="utf-8")
    before = home.files()
    assert before and all("/Family/" in p for p in before)
    target = home.out.parent / "Documents"
    manual = hand_saved(target / "Kontoauszuege" / "Family")
    home.configure(home_account_folder="Other", documents_dir=str(target))
    code, said = move(home, monkeypatch)
    assert code != 0 and "destination folder could not be used" in said, said
    assert home.files() == before
    assert held_in(target) == {"Kontoauszuege/Family/manual.pdf": "manual"}
    manual.rename(home.out.parent / "elsewhere.pdf")
    assert move(home, monkeypatch)[0] == 0
    assert not home.files() and list(held_in(target).values()) == ["O1"]


# -- 4, an older copy the index alone names -----------------------------------------------------

def older_copy(home, **config):
    one_statement(home, filename_pattern=YEARLY, **config)
    assert home.run_all("--redownload")[0] == 0
    assert len(home.files()) == 2


def test_an_older_copy_in_a_year_folder_is_renamed_with_the_newer_one(home):
    older_copy(home)
    held = home.held()
    home.configure(filename_pattern="{year}/{month}/{date} {summary}")
    code, said = home.run("--rename", "--apply")
    assert code == 0 and "Renamed 2 file(s)" in said, said
    assert len(home.files()) == 2
    assert all(p.startswith("Kontoauszuege/2026/01/") for p in home.files())
    index_names_every_file(home, home.out)
    assert home.held() == held
    assert "Every file is already named" in home.run("--rename")[1]


@pytest.mark.parametrize("before, after", [("Family", "Family"), ("", "Family"),
                                           ("Family", "Other")])
def test_an_older_copy_is_renamed_with_the_newer_one_with_the_setting_on(
        home, before, after):
    older_copy(home, home_account_folder=before)
    held = home.held()
    home.configure(home_account_folder=after,
                   filename_pattern="{year}/{month}/{date} {summary}")
    code, said = home.run("--rename", "--apply")
    assert code == 0 and "Renamed 2 file(s)" in said, said
    assert len(home.files()) == 2
    assert all(p.startswith("Kontoauszuege/%s/2026/01/" % after) for p in home.files())
    index_names_every_file(home, home.out)
    assert home.held() == held
    assert "Every file is already named" in home.run("--rename")[1]


@pytest.mark.parametrize("setting", ["", "Family"])
def test_an_older_copy_whose_account_the_index_does_not_say_is_left(home, setting):
    older_copy(home, home_account_folder=setting)
    index = home.out / "ING Document Index.csv"
    with index.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    for row in rows:
        row[docs.DOCUMENT_KEY_COLUMN] = ""
    with index.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    current = {r["pdf_path"] for r in home.store("progress.json").values()}
    older = [p for p in home.files() if str(home.out / p) not in current]
    home.configure(filename_pattern="{year}/{month}/{date} {summary}")
    home.run("--rename", "--apply")
    assert len(older) == 1 and older[0] in home.files()


def test_an_older_copy_of_a_childs_statement_stays_in_the_childs_folder(home):
    three_accounts(home)
    assert home.run_all()[0] == 0 and home.run_all("--redownload")[0] == 0
    before = home.files()
    home.configure(filename_pattern="{date} {summary} neu")
    home.run("--rename", "--apply")
    after = home.files()
    assert len(after) == len(before)
    for child in (MIA, LEO):
        assert (sorted(w for p, w in after.items() if "/%s/" % child in p)
                == sorted(w for p, w in before.items() if "/%s/" % child in p))
        assert all("/%s/" % child in p for p, w in after.items() if w[0] == child[0])


# -- 5, a destination that cannot be listed -----------------------------------------------------

NO_LISTING = pytest.mark.skipif(
    os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a folder this user may not list")


@NO_LISTING
def test_a_move_into_a_year_folder_that_cannot_be_listed(home, monkeypatch):
    one_statement(home, filename_pattern=YEARLY)
    target = home.out.parent / "Documents"
    folder = target / "Kontoauszuege" / "2026"
    folder.mkdir(parents=True)
    home.configure(documents_dir=str(target))
    folder.chmod(0o300)
    try:
        code, said = move(home, monkeypatch)
    finally:
        folder.chmod(0o700)
    assert code == 0 and not home.files(), said
    assert list(held_in(target).values()) == ["O1"]


@NO_LISTING
def test_a_named_home_folder_that_cannot_be_listed_is_still_refused(home, monkeypatch):
    """Whose files it holds cannot be asked, so nothing is filed in it."""
    one_statement(home, home_account_folder=OWN)
    before = home.files()
    target = home.out.parent / "Documents"
    folder = target / "Kontoauszuege" / OWN
    folder.mkdir(parents=True)
    home.configure(documents_dir=str(target))
    folder.chmod(0o300)
    try:
        code, said = move(home, monkeypatch)
    finally:
        folder.chmod(0o700)
    assert code != 0 and home.files() == before and not held_in(target), said


# -- 8, a home folder named like a kind folder --------------------------------------------------

@pytest.mark.parametrize("holds_another_pdf", [True, False])
def test_a_home_folder_named_like_a_kind_folder_is_checked_when_kind_folders_go_off(
        home, monkeypatch, holds_another_pdf):
    one_statement(home, home_account_folder="Kontoauszuege",
                  filename_pattern="{date} {summary} {kind}")
    target = home.out.parent / "Documents"
    home.configure(documents_dir=str(target))
    assert move(home, monkeypatch)[0] == 0
    before = held_in(target)
    assert [Path(p).parent.as_posix() for p in before] == ["Kontoauszuege/Kontoauszuege"]
    if holds_another_pdf:
        hand_saved(target / "Kontoauszuege")
    before = held_in(target)
    home.configure(kind_folders=False)
    code, said = move(home, monkeypatch)
    if not holds_another_pdf:
        # Up out of the folder of its kind, into the home account's own.
        assert code == 0, said
        assert held_in(target) == {"Kontoauszuege/" + Path(p).name: "O1" for p in before}
        index_names_every_file(home, target)
        assert move(home, monkeypatch)[0] == 0
        assert held_in(target) == {"Kontoauszuege/" + Path(p).name: "O1" for p in before}
        return
    assert held_in(target) == before
    assert code != 0 and "destination folder could not be used" in said, said
