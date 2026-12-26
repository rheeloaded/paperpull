"""Rename and Move read one filing root for a document saved under an earlier
documents folder layout (#429, #450).

Without kind folders a document is at root / the pattern's folders / name,
and nothing said which folder was the root. Rename and the Move each read it
from the folders in the path and the order the documents folders were used
in, and once two documents folders nest, two files in one folder can have two
roots and neither reading can tell. Now the Move writes down the documents
folder it files each document in, worked out before anything moves, and both
ask that first.

Each test here files its documents the way a person's run does, a download
into the output folder and then the Move, so what the Move wrote down is what
is read. Every folder is a throwaway one under tmp_path, and every name and
account is invented.
"""
import json
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from paperpull_core import renaming, storage  # noqa: E402
from test_kind_filename_patterns import (INDEX, INDEX_COLUMNS, YEARLY,  # noqa: E402,F401
                                         _FlatBrokerage, clean_naming_state)

ARCHIVE_TAX = "Archive/{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
CARD_STATEMENTS = "Statements/{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
BY_ACCOUNT = "{account}/" + YEARLY
# How an index names whose document a row is. Capital One, IBKR, Schwab and
# Vanguard fill an Account column. Ally and Amex, like most apps, have none.
ACCOUNT_COLUMNS = ["filled", "blank", "missing"]


class Filing(_FlatBrokerage):
    """The synthetic brokerage, with each document downloaded into the output
    folder and filed by the Move, as a run files it."""

    def __init__(self, tmp_path: Path, account_column: str = "filled"):
        super().__init__(tmp_path)
        self.top = tmp_path
        self.account_column = account_column
        if account_column == "missing":
            columns = [c for c in INDEX_COLUMNS if c != "Account"]
            self.index_csv = storage.CsvFile(self.out / INDEX, columns, self.out / "Backups")
        self.new = []

    def layout(self, docs: Path, *, kind_patterns=None, pattern=YEARLY, kind_folders=False,
               accounts=None, inside=None) -> None:
        """Set the documents folder, the patterns and the account map, as a
        person editing the config between two runs does. `inside` is an
        account map with a folder inside the documents folder itself, which
        a config is refused (set_account_documents_dirs) and Paths can still
        be given, as the tests of nested account folders give it."""
        self.docs = docs
        docs.mkdir(parents=True, exist_ok=True)
        cfg = {"output_dir": str(self.out), "documents_dir": str(docs),
               "kind_folders": kind_folders, "filename_pattern": pattern,
               "filename_pattern_statements": pattern}
        if kind_patterns:
            cfg["kind_filename_patterns"] = kind_patterns
        if accounts:
            cfg["account_documents_dirs"] = {a: str(p) for a, p in accounts.items()}
        self.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        self.config = storage.load_config(self.cfg_path)
        self.config["max_path_length"] = max(240, len(str(self.top)) + 160)
        self.paths = storage.Paths(self.out, account_documents_dirs=(
            {a: str(p) for a, p in inside.items()} if inside else None))

    def download(self, key: str, category: str = "Statement", account: str = "Brokerage 0001",
                 date: str = "2025-01-31") -> Path:
        """A document saved and checked in the folder of its kind in the
        output folder, where a download leaves it for the Move."""
        rec = {"date": date, "category": category, "summary": category,
               "title": category, "account": account}
        name = storage.build_pdf_filename(date, category, "", record=rec)
        path = storage.unique_path(self.paths.folder_for(category), name,
                                   self.config["max_path_length"])
        body = ("%PDF-1.4\n%% " + key + "\n").encode("ascii")
        path.write_bytes(body)
        row = {"Document Date": date, "Document Title": category,
               "Document Summary": category, "PDF Filename": path.name,
               "PDF Full Path": str(path), "Processing Status": "Completed", "Notes": ""}
        if self.account_column != "missing":
            row["Account"] = account if self.account_column == "filled" else ""
        self.index_csv.append_rows([row])
        self.progress.update(key, {**rec, "pdf_path": str(path), "pdf_filename": path.name,
                                   "downloaded_ok": True, "state": "Completed"})
        self.docs_by_key[key] = body
        self.new.append(path)
        return path

    def run(self, monkeypatch, move=None):
        """Rename, or the Move of every document ("1") or of what the last
        run saved ("new"), as the panel asks for each."""
        if move is None:
            monkeypatch.delenv(renaming.MOVE_DOCUMENTS_ENV, raising=False)
        else:
            monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, move)
            (self.out / "new-this-run.txt").write_text(
                "".join("%s\n" % p for p in self.new), encoding="utf-8")
            self.new = []
        return self.rename()

    def ran(self, monkeypatch, move=None) -> str:
        code, said = self.run(monkeypatch, move)
        assert code == 0, said
        self.follows()
        return said

    def filed(self, monkeypatch, key: str, **document) -> None:
        """One new download, moved alone as the panel moves it."""
        self.download(key, **document)
        said = self.ran(monkeypatch, "new")
        assert "Moved 1 file(s)" in said, said

    def follows(self) -> None:
        """The index and the run state each name every document where it is."""
        rows = storage.CsvFile(self.out / INDEX, self.index_csv.columns).read_all()
        self.progress.save()
        on_disk = storage.JsonStore(self.out / "progress.json")
        on_disk.load()
        for key, body in self.docs_by_key.items():
            path = Path(on_disk.data[key]["pdf_path"])
            assert path.read_bytes() == body, key
            assert [r["PDF Filename"] for r in rows
                    if r["PDF Full Path"] == str(path)] == [path.name], key

    def where(self) -> dict:
        """Each document by its key, with where it is under tmp_path."""
        found = {}
        for path in self.top.rglob("*.pdf"):
            found.setdefault(path.read_bytes(), []).append(path.relative_to(self.top).as_posix())
        assert all(len(found.get(body, ())) == 1 for body in self.docs_by_key.values()), found
        return {key: found[body][0] for key, body in self.docs_by_key.items()}

    def path_of(self, key: str) -> Path:
        return self.top / self.where()[key]

    def roots_of(self, key: str) -> list:
        """The documents folders written down for a document, read afresh."""
        return storage.Paths(self.out).filed_roots(self.path_of(key))

    def forget_roots(self) -> None:
        """As an earlier version left the list, each file and no folder."""
        listed = json.loads(self.paths.filed_flat_json.read_text(encoding="utf-8"))
        listed.pop("roots", None)
        self.paths.filed_flat_json.write_text(json.dumps(listed), encoding="utf-8")
        self.paths = storage.Paths(self.out)


def named(folder: str, kind: str = "Statement", date: str = "2025-01-31") -> str:
    return "%s/%s %s.pdf" % (folder, date, kind)


def key_of(folder: Path) -> str:
    return storage.folder_digest(folder)


# -- the four cases of #429 -----------------------------------------------------------------

@pytest.mark.parametrize("override", [None, "Archive/{date:yyyy-mm-dd}[ {kind}][ ({part})]"])
@pytest.mark.parametrize("operation", ["rename", "move", "move elsewhere"])
def test_case_1_a_pattern_folder_that_was_a_flat_root_once_its_override_goes(
        tmp_path, monkeypatch, override, operation):
    """docs/Archive was the documents folder, then docs with tax documents
    under Archive/{year}. Both documents are in docs/Archive/2025, one filed
    in docs/Archive and one in docs, and the override then goes or loses
    {year}, so the pattern no longer says which is which."""
    app = Filing(tmp_path)
    docs = app.docs
    app.layout(docs / "Archive")
    app.filed(monkeypatch, "statement")
    app.layout(docs, kind_patterns={"Tax Document": ARCHIVE_TAX})
    app.filed(monkeypatch, "tax", category="Tax Document")
    assert app.where() == {"statement": named("docs/Archive/2025"),
                           "tax": named("docs/Archive/2025", "Tax Document")}

    app.layout(tmp_path / "Elsewhere" if operation == "move elsewhere" else docs,
               kind_patterns={"Tax Document": override} if override else None)
    app.ran(monkeypatch, None if operation == "rename" else "1")

    # Rename files each in the folder it was filed in, by the pattern now.
    # The Move takes each from that folder, with the folders it has inside it.
    assert app.where() == {
        "rename": {"statement": named("docs/Archive/2025"),
                   "tax": named("docs/Archive" if override else "docs/2025", "Tax Document")},
        "move": {"statement": named("docs/2025"),
                 "tax": named("docs/Archive/2025", "Tax Document")},
        "move elsewhere": {"statement": named("Elsewhere/2025"),
                           "tax": named("Elsewhere/Archive/2025", "Tax Document")},
    }[operation]


@pytest.mark.parametrize("written_down", [True, False])
def test_case_2_a_folder_used_with_kind_folders_before_it_was_filed_in_flat(
        tmp_path, monkeypatch, written_down):
    """docs was used with kind folders first, so it is the older folder in
    documents-folders.json, and the younger where documents were filed
    without them. Documents an earlier version filed, with no folder written
    down, are read by that order."""
    app = Filing(tmp_path)
    docs = app.docs
    app.layout(docs, kind_folders=True)
    app.filed(monkeypatch, "statement")
    assert app.where() == {"statement": named("docs/Statements/2025")}
    app.layout(docs / "Archive")
    app.ran(monkeypatch, "1")
    assert app.where() == {"statement": named("docs/Archive/2025")}
    app.layout(docs, kind_patterns={"Tax Document": ARCHIVE_TAX})
    app.filed(monkeypatch, "tax", category="Tax Document")
    assert [Path(p).name for p in json.loads(
        app.paths.flat_documents_json.read_text(encoding="utf-8"))] == ["Archive", "docs"]
    if not written_down:
        app.forget_roots()

    app.layout(tmp_path / "Elsewhere",
               kind_patterns={"Tax Document": ARCHIVE_TAX.replace("Archive", "Tax Forms")})
    app.ran(monkeypatch, "1")

    assert app.where() == {"statement": named("Elsewhere/2025"),
                           "tax": named("Elsewhere/Archive/2025", "Tax Document")}


@pytest.mark.parametrize("account_column", ACCOUNT_COLUMNS)
@pytest.mark.parametrize("move", [False, True])
def test_case_3_one_accounts_folder_is_not_the_root_of_anothers_documents(
        tmp_path, monkeypatch, move, account_column):
    """Two cards' statements are under CreditCards/Statements/2025, then
    only Card B is given CreditCards/Statements for its own. Card A's
    statement was never filed in Card B's folder."""
    app = Filing(tmp_path, account_column)
    cards = tmp_path / "CreditCards"
    by_kind = {"Statement": CARD_STATEMENTS}
    app.layout(cards, kind_patterns=by_kind)
    app.filed(monkeypatch, "a", account="Card A")
    app.filed(monkeypatch, "b", account="Card B", date="2025-02-28")
    before = {"a": named("CreditCards/Statements/2025"),
              "b": named("CreditCards/Statements/2025", date="2025-02-28")}
    assert app.where() == before

    app.layout(tmp_path / "Elsewhere", kind_patterns=by_kind,
               accounts={"Card B": cards / "Statements"})
    app.ran(monkeypatch, "1" if move else None)

    expected = dict(before)
    if move:
        # Card A's goes to the documents folder with the folders it has.
        # Card B's is in Card B's folder already.
        expected["a"] = named("Elsewhere/Statements/2025")
    else:
        # Card A's is named right where it is. Card B's folder is its own
        # now, so the pattern files it there, as before this change.
        expected["b"] = named("CreditCards/Statements/Statements/2025", date="2025-02-28")
    assert app.where() == expected


def test_case_4_a_move_of_everything_after_the_panel_moved_one_new_download(
        tmp_path, monkeypatch):
    """Statements are in docs/Archive by {year}, then the documents folder is
    docs by {account}/{year} and the panel moves one new download there. The
    older statement's year folder and the younger parent made it look filed
    in docs already, so the Move of everything left it behind."""
    app = Filing(tmp_path)
    docs = app.docs
    app.layout(docs / "Archive")
    app.filed(monkeypatch, "older")
    app.layout(docs, pattern=BY_ACCOUNT)
    app.filed(monkeypatch, "new", date="2025-02-28")
    new = named("docs/Brokerage 0001/2025", date="2025-02-28")
    assert app.where() == {"older": named("docs/Archive/2025"), "new": new}

    said = app.ran(monkeypatch, "1")

    assert "Moved 1 file(s)" in said, said
    assert app.where() == {"older": named("docs/2025"), "new": new}


@pytest.mark.parametrize("first", ["rename", "move"])
def test_a_document_where_todays_pattern_files_it_in_its_own_folder_stays_for_both(
        tmp_path, monkeypatch, first):
    """A tax document was filed in docs/Archive by {year}. With docs for the
    documents folder and tax documents under Archive/{year}, it is in the
    very folder it would be filed in today. The Move has always left such a
    document, so Rename has to as well, whatever folder was written down,
    or one would take it out and the other put it back."""
    app = Filing(tmp_path)
    docs = app.docs
    app.layout(docs / "Archive")
    app.filed(monkeypatch, "tax", category="Tax Document")
    before = {"tax": named("docs/Archive/2025", "Tax Document")}
    assert app.where() == before and app.roots_of("tax") == [key_of(docs / "Archive")]

    app.layout(docs, kind_patterns={"Tax Document": ARCHIVE_TAX})
    for move in (("1", None) if first == "move" else (None, "1")) * 2:
        said = app.ran(monkeypatch, move)
        assert "Moved" not in said and "Renamed" not in said, said
        assert app.where() == before


# -- the folder is worked out before anything moves (#450) ------------------------------------

@pytest.mark.parametrize("account_column", ACCOUNT_COLUMNS)
def test_a_row_with_no_account_is_written_down_in_its_mapped_account_folder(
        tmp_path, monkeypatch, account_column):
    """Ally's index has no Account column, so whose a document is comes from
    its record, found by the row's path. Asked once the index names the new
    path, no record is found and the general documents folder was written
    down for a file in Card B's. With Card B's folder then taken out of the
    map, every Move left the file there as one filed in docs already."""
    app = Filing(tmp_path, account_column)
    docs = app.docs
    app.layout(docs, inside={"Card B": docs / "CardB"})
    app.filed(monkeypatch, "a", account="Card A")
    app.filed(monkeypatch, "b", account="Card B", date="2025-02-28")
    assert app.where() == {"a": named("docs/2025"),
                           "b": named("docs/CardB/2025", date="2025-02-28")}
    assert app.roots_of("a") == [key_of(docs)]
    assert app.roots_of("b") == [key_of(docs / "CardB")]

    app.layout(docs)
    said = app.ran(monkeypatch, "1")

    assert "Moved 1 file(s)" in said, said
    assert app.where() == {"a": named("docs/2025"), "b": named("docs/2025", date="2025-02-28")}
    assert app.roots_of("b") == [key_of(docs)]


def test_the_folder_written_down_is_the_one_the_plan_chose(tmp_path, monkeypatch):
    """What is written down is each change's own destination from the plan,
    which is made while every row still names its old path."""
    app = Filing(tmp_path, "blank")
    docs = app.docs
    app.layout(docs, inside={"Card B": docs / "CardB"})
    app.download("b", account="Card B")
    planned = {}
    real = renaming.apply

    def spy(changes, *a, **kw):
        planned.update({c.new_path.name: c.home for c in changes if c.renaming})
        return real(changes, *a, **kw)

    monkeypatch.setattr(renaming, "apply", spy)
    app.ran(monkeypatch, "new")
    assert planned == {"2025-01-31 Statement.pdf": docs / "CardB"}
    assert app.roots_of("b") == [key_of(docs / "CardB")]


# -- a folder written down is right, or there is none -------------------------------------------

def _filed_in_archive_then_documents_above_it(tmp_path, monkeypatch) -> Filing:
    app = Filing(tmp_path)
    docs = app.docs
    app.layout(docs / "Archive")
    app.filed(monkeypatch, "statement")
    assert app.roots_of("statement") == [key_of(docs / "Archive")]
    app.layout(docs)
    return app


def test_a_refused_rename_leaves_the_file_and_its_folder_for_the_next_move(
        tmp_path, monkeypatch):
    app = _filed_in_archive_then_documents_above_it(tmp_path, monkeypatch)

    def refused(source, target):
        raise PermissionError("in use")

    with monkeypatch.context() as held:
        held.setattr(renaming, "_retried_rename", refused)
        app.ran(held, "1")
    assert app.where() == {"statement": named("docs/Archive/2025")}
    assert app.roots_of("statement") == [key_of(app.docs / "Archive")]

    app.ran(monkeypatch, "1")

    assert app.where() == {"statement": named("docs/2025")}
    assert app.roots_of("statement") == [key_of(app.docs)]


def test_a_move_put_back_for_a_ledger_that_cannot_be_written_keeps_the_folder_it_had(
        tmp_path, monkeypatch):
    app = _filed_in_archive_then_documents_above_it(tmp_path, monkeypatch)

    def held_open(self, rows, backup=True):
        raise PermissionError("open elsewhere")

    with monkeypatch.context() as held:
        held.setattr(storage.CsvFile, "rewrite", held_open)
        code, said = app.run(held, "1")
    assert code == 1 and "every file was put back" in said, said
    assert app.where() == {"statement": named("docs/Archive/2025")}
    assert app.roots_of("statement") == [key_of(app.docs / "Archive")]

    app.ran(monkeypatch, "1")

    assert app.where() == {"statement": named("docs/2025")}


def test_no_folder_is_written_down_while_a_file_is_on_its_way(tmp_path, monkeypatch):
    """The folder a file leaves is taken out before it moves, in the write
    that lists the file, so a run that ends there leaves no folder written
    down for it, never the one it left."""
    app = _filed_in_archive_then_documents_above_it(tmp_path, monkeypatch)
    seen = {}

    def stopped(changes, *a, **kw):
        seen["roots"] = app.roots_of("statement")
        raise KeyboardInterrupt

    monkeypatch.setattr(renaming, "apply", stopped)
    with pytest.raises(KeyboardInterrupt):
        app.run(monkeypatch, "1")
    assert seen["roots"] == []
    assert app.where() == {"statement": named("docs/Archive/2025")}
    assert storage.Paths(app.out).filed_here(app.path_of("statement"))


def test_a_folder_that_cannot_be_written_down_after_the_move_is_said_and_none_is_kept(
        tmp_path, monkeypatch):
    app = _filed_in_archive_then_documents_above_it(tmp_path, monkeypatch)
    real = storage.atomic_write_text
    writes = []

    def refuse_the_second(path, text, encoding="utf-8", **how):
        if Path(path).name == storage.FILED_FLAT:
            writes.append(path)
            if len(writes) > 1:
                raise PermissionError("locked")
        return real(path, text, encoding, **how)

    with monkeypatch.context() as held:
        held.setattr(storage, "atomic_write_text", refuse_the_second)
        said = app.ran(held, "1")
    assert "Moved 1 file(s)" in said, said
    assert "%s could not be written (PermissionError)" % storage.FILED_FLAT in said, said
    assert app.where() == {"statement": named("docs/2025")}
    assert app.roots_of("statement") == []
    assert storage.Paths(app.out).filed_here(app.path_of("statement")), "still held"


def _stuck_after_a_failed_undo(app, monkeypatch, index_written_back: bool):
    """The run state cannot be written after the index was, and the moved
    file cannot go back, since a file has come under the name it had."""
    old = app.path_of("statement")
    real_apply, real_rewrite = renaming.apply, storage.CsvFile.rewrite
    rewrites = []

    def apply_then_taken(changes, say=print):
        result = real_apply(changes, say=say)
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"%PDF- somebody else's")
        return result

    def rewrite(self, rows, backup=True):
        rewrites.append(self.path)
        if len(rewrites) > 1 and not index_written_back:
            raise PermissionError("open elsewhere")
        return real_rewrite(self, rows, backup)

    def refuse(progress, result, **how):
        raise PermissionError("locked")

    with monkeypatch.context() as held:
        held.setattr(renaming, "apply", apply_then_taken)
        held.setattr(storage.CsvFile, "rewrite", rewrite)
        held.setattr(renaming, "update_progress", refuse)
        code, said = app.run(held, "1")
    assert code == 1 and "could not put back the files it had renamed" in said, said
    old.unlink()
    return said


def test_a_file_left_moved_by_a_failed_undo_has_its_folder_when_the_index_names_it_there(
        tmp_path, monkeypatch):
    app = _filed_in_archive_then_documents_above_it(tmp_path, monkeypatch)
    said = _stuck_after_a_failed_undo(app, monkeypatch, index_written_back=False)
    assert "could not be put back either" in said, said
    assert app.where() == {"statement": named("docs/2025")}
    rows = storage.CsvFile(app.out / INDEX, INDEX_COLUMNS).read_all()
    assert [r["PDF Full Path"] for r in rows] == [str(app.path_of("statement"))]
    assert app.roots_of("statement") == [key_of(app.docs)]


def test_a_file_left_moved_that_the_index_names_where_it_was_has_no_folder_written_down(
        tmp_path, monkeypatch):
    """The person is told to rename it back by hand, and whether they did
    cannot be told from here, so neither folder is written down for it."""
    app = _filed_in_archive_then_documents_above_it(tmp_path, monkeypatch)
    said = _stuck_after_a_failed_undo(app, monkeypatch, index_written_back=True)
    assert "rename each back to it by hand" in said, said
    assert app.where() == {"statement": named("docs/2025")}
    assert app.roots_of("statement") == []


# -- the list itself --------------------------------------------------------------------------

def test_a_brief_failure_to_read_the_list_never_writes_away_what_it_holds(
        tmp_path, monkeypatch):
    """The first read of a run failed, a virus scanner holding the file say,
    and what was read then is nothing. Writing more into the list wrote that
    nothing over every document it held (#450)."""
    app = Filing(tmp_path)
    app.layout(app.docs)
    app.filed(monkeypatch, "first")
    first = app.path_of("first")
    again = app.download("second", date="2025-02-28")
    paths = storage.Paths(app.out)
    real = storage.shared_folder.open_to_read
    refused = []

    def refuse_once(path, *a, **kw):
        if Path(path).name == storage.FILED_FLAT and not refused:
            refused.append(path)
            raise PermissionError("held")
        return real(path, *a, **kw)

    monkeypatch.setattr(storage.shared_folder, "open_to_read", refuse_once)
    assert not paths.filed_here(first), "nothing is held while it cannot be read"
    paths.remember_filed([again])

    reread = storage.Paths(app.out)
    assert reread.filed_here(first) and reread.filed_here(again)
    assert reread.filed_roots(first) == [key_of(app.docs)]


def test_a_list_that_still_cannot_be_read_is_not_written(tmp_path, monkeypatch):
    app = Filing(tmp_path)
    app.layout(app.docs)
    app.filed(monkeypatch, "first")
    first = app.path_of("first")
    written = app.paths.filed_flat_json.read_text(encoding="utf-8")
    paths = storage.Paths(app.out)
    pairs = paths.remember_filed([first])
    real = storage.shared_folder.open_to_read

    def refuse(path, *a, **kw):
        if Path(path).name == storage.FILED_FLAT:
            raise PermissionError("held")
        return real(path, *a, **kw)

    unread = storage.Paths(app.out)
    monkeypatch.setattr(storage.shared_folder, "open_to_read", refuse)
    assert not unread.filed_here(first)
    with pytest.raises(OSError):
        unread.remember_filed_roots(pairs, [tmp_path / "Elsewhere"])
    with pytest.raises(OSError):
        unread.remember_filed([first])
    assert app.paths.filed_flat_json.read_text(encoding="utf-8") == written


def test_each_copy_of_a_document_has_the_folder_it_is_in(tmp_path, monkeypatch):
    """The folders are kept for each copy with those bytes, so one copy
    leaving a folder leaves the other's written down."""
    app = Filing(tmp_path)
    first, second = app.docs, tmp_path / "Elsewhere"
    app.layout(first)
    app.filed(monkeypatch, "statement")
    path = app.path_of("statement")
    paths = storage.Paths(app.out)
    pairs = paths.remember_filed([path])
    paths.remember_filed_roots(pairs, [first])
    assert storage.Paths(app.out).filed_roots(path) == [key_of(first)] * 2
    paths.remember_filed([path], leaving=[first])
    assert storage.Paths(app.out).filed_roots(path) == [key_of(first)]
    paths.remember_filed_roots(pairs, [second])
    assert storage.Paths(app.out).filed_roots(path) == [key_of(first), key_of(second)]
    paths.remember_filed_roots(pairs, [None])
    assert storage.Paths(app.out).filed_roots(path) == [key_of(first), key_of(second)]


@pytest.mark.parametrize("roots", [
    "not a list", [["a", "b", ["c"]]], [[1, "0" * 64, "0" * 64]], [[1, "0" * 64, [5, "", "docs"]]],
    [[True, "0" * 64, ["0" * 64]]], {"0" * 64: ["0" * 64]},
])
def test_folders_that_cannot_be_read_as_written_leave_the_files_held(
        tmp_path, monkeypatch, roots):
    """A list an earlier version wrote names no folder, and folders damaged
    or edited are read as none. Either way each file is held as before."""
    app = Filing(tmp_path)
    app.layout(app.docs)
    app.filed(monkeypatch, "statement")
    path = app.path_of("statement")
    for damaged in (roots, None):
        listed = json.loads(app.paths.filed_flat_json.read_text(encoding="utf-8"))
        listed.pop("roots", None)
        if damaged is not None:
            listed["roots"] = damaged
        app.paths.filed_flat_json.write_text(json.dumps(listed), encoding="utf-8")
        reread = storage.Paths(app.out)
        assert not reread.filed_unreadable()
        assert reread.filed_here(path) and reread.filed_roots(path) == []


def test_a_list_with_no_folders_is_written_as_it_always_was(tmp_path):
    app = Filing(tmp_path)
    app.layout(app.docs)
    path = app.docs / "a.pdf"
    path.write_bytes(b"%PDF-1.4\n% a\n")
    app.paths.remember_filed([path])
    assert set(json.loads(app.paths.filed_flat_json.read_text(encoding="utf-8"))) == {"files"}


# -- what is read from it ---------------------------------------------------------------------

def _homes(folders, written, **how):
    flat = [storage.flat_root(folder, lambda path: True) for folder in folders]
    return renaming._Homes(flat, filed_roots=lambda path: [key_of(f) for f in written], **how)


def test_only_a_folder_the_app_knows_and_the_file_is_in_is_taken(tmp_path):
    docs, archive, other = tmp_path / "docs", tmp_path / "docs" / "Archive", tmp_path / "other"
    for folder in (archive / "2025", other):
        folder.mkdir(parents=True)
    path = archive / "2025" / "a.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    assert _homes([docs, archive], [docs]).filing_root(path) == docs
    assert _homes([docs, archive], [archive]).filing_root(path) == archive
    # Written down in a folder the app no longer knows, or one the file is
    # not in, as after the folders were moved by hand. Not told, so the
    # folders are read as before.
    assert _homes([archive], [docs]).filing_root(path) is None
    assert _homes([docs, archive, other], [other]).filing_root(path) is None
    assert _homes([docs, archive], []).filing_root(path) is None
    assert renaming._Homes([storage.flat_root(docs, lambda p: True)]).filing_root(path) is None


def test_copies_of_one_document_filed_in_two_folders_are_not_told_apart_by_guessing(tmp_path):
    docs, archive = tmp_path / "docs", tmp_path / "docs" / "Archive"
    (archive / "2025").mkdir(parents=True)
    path = archive / "2025" / "a.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    assert _homes([docs, archive], [docs, archive]).filing_root(path) is None
    assert _homes([docs, archive], [archive, archive]).filing_root(path) == archive


def test_a_file_in_its_own_accounts_folder_inside_the_folder_written_down_is_filed_there(
        tmp_path):
    docs, own = tmp_path / "docs", tmp_path / "docs" / "CardB"
    (own / "2025").mkdir(parents=True)
    (docs / "2025").mkdir()
    inside, outside = own / "2025" / "b.pdf", docs / "2025" / "a.pdf"
    for path in (inside, outside):
        path.write_bytes(b"%PDF-1.4\n")
    homes = _homes([docs, own], [docs])
    assert homes.filing_root(inside, own) == own
    assert homes.filing_root(inside, docs) == docs, "another account's folder is not its own"
    assert homes.filing_root(outside, own) == docs
    assert homes.filing_root(inside, lambda: own) == own, "asked for it when it is needed"


def test_a_file_where_its_name_files_it_in_its_own_accounts_folder_is_filed_there(tmp_path):
    docs, archive = tmp_path / "docs", tmp_path / "docs" / "Archive"
    (archive / "2025").mkdir(parents=True)
    path = archive / "2025" / "a.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    homes = _homes([docs, archive], [archive])
    here = storage.FileName("a.pdf", "Archive/2025")
    assert homes.filing_root(path, docs, here) == docs
    assert homes.filing_root(path, docs, lambda: here) == docs
    # Named for another folder, or with no name to go by, it is filed
    # where it was written down.
    assert homes.filing_root(path, docs, storage.FileName("a.pdf", "2025")) == archive
    assert homes.filing_root(path, docs, "") == archive
    assert homes.filing_root(path, docs) == archive
    # And never in a folder that is not a documents folder of the app's.
    assert homes.filing_root(path, tmp_path, storage.FileName("a.pdf", "docs/Archive/2025")) \
        == archive


def test_a_folder_listed_under_two_spellings_is_known_by_either(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    try:
        (tmp_path / "link").symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("links cannot be made here")
    (real / "a.pdf").write_bytes(b"%PDF-1.4\n")
    for spelled in ("link", "real"):
        homes = _homes([tmp_path / "link", tmp_path / "real"], [tmp_path / spelled])
        assert homes.filing_root(real / "a.pdf") is not None, spelled


# -- any order of changes -----------------------------------------------------------------------

# Of the 600 seeds tried while this was written, these four left a document
# in a former documents folder before folders were written down. The other
# eight are any eight.
SEEDS = [84, 242, 392, 394, 0, 1, 2, 3, 4, 5, 6, 7]


@pytest.mark.parametrize("seed", SEEDS)
def test_whatever_the_changes_every_document_ends_where_todays_layout_files_it(
        tmp_path, monkeypatch, capsys, seed):
    """A run of layout changes, downloads, Moves and Renames in an order a
    seed picks, among documents folders inside one another, patterns with
    fixed folders and an account given a former documents folder. After
    every step each document is there once with its bytes and its ledgers
    name it, and a document the Move moved has its account's documents
    folder written down. After the Move of everything and then Rename, each
    document is where a new download of it would be filed today, and
    neither has anything more to do."""
    rng = random.Random(seed)
    app = Filing(tmp_path, rng.choice(ACCOUNT_COLUMNS))
    docs = app.docs
    folders = [docs, docs / "Archive", tmp_path / "Elsewhere", docs / "Archive" / "Deep"]
    by_kind = [None, {"Tax Document": ARCHIVE_TAX},
               {"Tax Document": ARCHIVE_TAX.replace("Archive", "Tax Forms")},
               {"Statement": CARD_STATEMENTS},
               {"Tax Document": "Deep/{date:yyyy-mm-dd}[ {kind}][ ({part})]"},
               {"Statement": ARCHIVE_TAX}]
    maps = [None, None, {"Card B": docs / "Archive"}, {"Card B": tmp_path / "CardB"},
            {"Card B": docs / "Archive" / "Deep"}, {"Card A": docs},
            {"Card B": tmp_path / "Elsewhere" / "B"}]
    records, log = {}, []

    def layout():
        app.layout(rng.choice(folders), pattern=rng.choice([YEARLY, BY_ACCOUNT]),
                   kind_patterns=rng.choice(by_kind), accounts=rng.choice(maps))
        log.append(("layout", app.docs.relative_to(tmp_path).as_posix()))

    def step(what, before):
        code, said = app.run(monkeypatch, {"new": "new", "move": "1"}.get(what))
        log.append(what)
        assert code == 0, (said, log)
        app.follows()
        where = app.where()
        for key, at in where.items():
            roots = app.roots_of(key)
            if what != "rename" and before.get(key) != at:
                home = app.paths.documents_for(records[key]["account"])
                assert roots == [key_of(home)] and home in (tmp_path / at).parents, (key, at, log)
            assert len(roots) <= (0 if at.startswith("out/") else 1), (key, at, log)
        return where

    layout()
    where = {}
    for _ in range(rng.randint(4, 9)):
        what = rng.choice(["new", "new", "move", "rename", "layout", "layout"])
        if what == "layout":
            layout()
            continue
        if what == "new":
            n = len(records) + 1
            category = rng.choice(["Statement", "Tax Document"])
            records["d%d" % n] = {"date": "2025-%02d-%02d" % (n, n), "category": category,
                                  "summary": category, "title": category,
                                  "account": rng.choice(["Card A", "Card B"])}
            rec = records["d%d" % n]
            app.download("d%d" % n, category=category, account=rec["account"], date=rec["date"])
        where = step(what, where)

    where = step("rename", step("move", where))
    for key, at in where.items():
        rec = records[key]
        today = storage.filing_folder(
            Path(app.paths.documents_for(rec["account"])),
            storage.build_pdf_filename(rec["date"], rec["category"], "", record=rec),
            app.config["max_path_length"])
        assert (tmp_path / at).parent == today, (key, at, log)
    assert step("move", where) == where, log
    assert step("rename", where) == where, log
    capsys.readouterr()
