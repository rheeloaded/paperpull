"""Optional per-kind filename pattern overrides (kind_filename_patterns, #340).

When kind_folders is false and statements use a yearly pattern such as
"{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]", setting kind_filename_patterns
(for example {"Tax Document": "Tax Documents/{date:yyyy-mm-dd}[ {kind}][ ({part})]",
"Letter": "Letters/{date:yyyy-mm-dd}[ {kind}][ ({part})]"}) files each listed
kind into its own layout while unmapped kinds fall back to the main pattern.
Left out, nothing changes for anyone.

Every name, account and document here is invented.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import naming, renaming, storage  # noqa: E402
from paperpull_core.spec import DOCUMENT, RECEIPT, AppSpec, Folder  # noqa: E402
from paperpull_core.storage import FileName, folder_of, unique_path  # noqa: E402

YEARLY = "{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
FLAT_TAX = "Tax Documents/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
FLAT_LETTER = "Letters/{date:yyyy-mm-dd}[ {kind}][ ({part})]"

INDEX = "Testco Document Index.csv"
INDEX_COLUMNS = [
    "Document Date", "Document Title", "Document Summary",
    "Account", "PDF Filename", "PDF Full Path", "Processing Status", "Notes",
]


@pytest.fixture(autouse=True)
def clean_naming_state(tmp_path, monkeypatch):
    spec = AppSpec(
        provider="Testco",
        project_dir=tmp_path,
        kind=DOCUMENT,
        folders=(
            Folder("statements", "Statements"),
            Folder("tax_documents", "Tax Documents"),
            Folder("manual_review", "Manual Review"),
        ),
        routes={"Statement": "statements", "Tax Document": "tax_documents"},
        default_route="statements",
    )
    monkeypatch.setattr(storage, "_SPEC", spec)
    monkeypatch.setattr(storage, "_PATTERN_WARNED", set())
    storage.set_filename_patterns({})
    naming.set_kind_aliases({})
    yield
    storage.set_filename_patterns({})
    naming.set_kind_aliases({})


# -- validation ----------------------------------------------------------------

@pytest.mark.parametrize("pattern", [
    FLAT_TAX,
    "Tax Documents/{date:yyyy-mm-dd} {summary}",
    "{year}/Tax Documents/{date:yyyy-mm-dd} {summary}",
    "{date:yyyy-mm-dd} {summary}",
])
def test_valid_per_kind_patterns_pass_check(pattern):
    assert naming.check(pattern, allow_fixed_folders=True) is None


def test_fixed_folders_are_still_refused_for_normal_patterns():
    problem = naming.check(FLAT_TAX)
    assert problem and 'the folder "Tax Documents" names no field' in problem


@pytest.mark.parametrize("pattern,says", [
    ("Tax Documents/{date} {merchant}", 'no field called "merchant"'),
    ("Tax Documents/{date", "{ is never closed"),
    ("Tax Documents/static", "names no field"),
    ("/Tax Documents/{date}", "at the start"),
    ("Tax Documents/{date}/", "at the end"),
    ("Tax Documents//{date}", "nothing between them"),
    ("../{date}", "cannot be used"),
    ("./{date}", "cannot be used"),
    ("CON/{date}", "cannot be used"),
    ("Tax:Docs/{date}", "cannot be used"),
    (".hidden/{date}", "cannot be used"),
    ("[Tax Documents]/{date}", "optional section with no field"),
    ("A/B/C/D/{date}", "at most 3 folders deep"),
    ("{{ date }}", "kept for a later template mode"),
])
def test_bad_per_kind_patterns_are_refused(pattern, says):
    problem = naming.check(pattern, allow_fixed_folders=True)
    assert problem and says in problem, problem


def test_bad_entry_warns_once_and_falls_back_without_breaking_valid_entries(capsys):
    cfg = {
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": {
            "Tax Document": "Tax Documents/{date} {merchant}",
            "Letter": FLAT_LETTER,
        },
    }
    storage.set_filename_patterns(cfg)
    out = capsys.readouterr().out
    assert 'no field called "merchant"' in out

    # Bad entry falls back to filename_pattern_statements.
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-DIV", "", record={"category": "Tax Document"},
    )
    assert tax == "2025-01-31 Tax Document.pdf" and folder_of(tax) == "2025"

    # Valid sibling entry still works.
    letter = storage.build_pdf_filename(
        "2025-03-10", "Rate Notice", "", record={"category": "Letter"},
    )
    assert letter == "2025-03-10 Letter.pdf" and folder_of(letter) == "Letters"

    # Reloading the same bad entry does not spam the warning.
    storage.set_filename_patterns(cfg)
    assert capsys.readouterr().out == ""


def test_non_dict_kind_filename_patterns_warns_once_and_falls_back(capsys):
    storage.set_filename_patterns({
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": ["not", "a", "dict"],
    })
    assert "must be a mapping" in capsys.readouterr().out
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-INT", "", record={"category": "Tax Document"},
    )
    assert folder_of(tax) == "2025"


# -- naming behavior -----------------------------------------------------------

def test_omitted_kind_filename_patterns_changes_nothing():
    storage.set_filename_patterns({"filename_pattern_statements": YEARLY})
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-INT", "", record={"category": "Tax Document"},
    )
    stmt = storage.build_pdf_filename(
        "2025-01-31", "Monthly Statement", "", record={"category": "Statement"},
    )
    assert tax == "2025-01-31 Tax Document.pdf" and folder_of(tax) == "2025"
    assert stmt == "2025-01-31 Statement.pdf" and folder_of(stmt) == "2025"


def test_kind_filename_patterns_matches_any_kind_case_insensitively():
    storage.set_filename_patterns({
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": {
            "tax document": FLAT_TAX,
            "Letter": FLAT_LETTER,
            "Trade Confirmation": "Confirmations/{date:yyyy-mm-dd} {summary}",
        },
    })
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-INT", "", record={"category": "Tax Document"},
    )
    letter = storage.build_pdf_filename(
        "2025-04-02", "Address Notice", "", record={"category": "Letter"},
    )
    confirm = storage.build_pdf_filename(
        "2025-05-12", "Buy Order", "", record={"category": "Trade Confirmation"},
    )
    stmt = storage.build_pdf_filename(
        "2025-01-31", "Monthly Statement", "", record={"category": "Statement"},
    )
    assert isinstance(tax, FileName)
    assert tax == "2025-01-31 Tax Document.pdf" and folder_of(tax) == "Tax Documents"
    assert letter == "2025-04-02 Letter.pdf" and folder_of(letter) == "Letters"
    assert confirm == "2025-05-12 Buy Order.pdf" and folder_of(confirm) == "Confirmations"
    assert stmt == "2025-01-31 Statement.pdf" and folder_of(stmt) == "2025"


def test_statement_can_also_live_in_kind_filename_patterns():
    storage.set_filename_patterns({
        "kind_filename_patterns": {
            "Statement": YEARLY,
            "Tax Document": FLAT_TAX,
        },
    })
    stmt = storage.build_pdf_filename(
        "2025-01-31", "Monthly Statement", "", record={"category": "Statement"},
    )
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-INT", "", record={"category": "Tax Document"},
    )
    other = storage.build_pdf_filename(
        "2025-01-31", "Policy Notice", "", record={"category": "Notice"},
    )
    assert stmt == "2025-01-31 Statement.pdf" and folder_of(stmt) == "2025"
    assert tax == "2025-01-31 Tax Document.pdf" and folder_of(tax) == "Tax Documents"
    assert other == "2025-01-31 Testco Policy Notice.pdf" and folder_of(other) == ""


def test_kind_filename_patterns_works_with_kind_aliases():
    naming.set_kind_aliases({"tax document": "Tax"})
    storage.set_filename_patterns({
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": {"Tax Document": FLAT_TAX},
    })
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-INT", "", record={"category": "Tax Document"},
    )
    assert tax == "2025-01-31 Tax.pdf"
    assert folder_of(tax) == "Tax Documents"


def test_receipt_apps_can_also_override_by_kind(tmp_path, monkeypatch):
    receipt_spec = AppSpec(provider="Shopco", project_dir=tmp_path, kind=RECEIPT)
    monkeypatch.setattr(storage, "_SPEC", receipt_spec)
    storage.set_filename_patterns({
        "kind_filename_patterns": {
            "Invoice": "Invoices/{date:yyyy-mm-dd} {summary}",
        },
    })
    inv = storage.build_pdf_filename("2025-01-31", "Widget", "Invoice")
    rec = storage.build_pdf_filename("2025-01-31", "Widget", "Receipt")
    assert inv == "2025-01-31 Widget.pdf" and folder_of(inv) == "Invoices"
    assert rec == "2025-01-31 Shopco Widget Receipt.pdf" and folder_of(rec) == ""


# -- rename preview, apply, empty folder cleanup, and no-overwrite -------------

class _FlatBrokerage:
    """Synthetic document app with kind_folders=False and a flat documents_dir."""

    def __init__(self, tmp_path: Path):
        self.out = tmp_path / "out"
        self.docs = tmp_path / "docs"
        self.out.mkdir()
        self.docs.mkdir()
        cfg = {
            "output_dir": str(self.out),
            "documents_dir": str(self.docs),
            "kind_folders": False,
            "filename_pattern": YEARLY,
            "filename_pattern_statements": YEARLY,
        }
        cfg_path = self.out / "config.json"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        self.config = storage.load_config(cfg_path)
        self.config["max_path_length"] = max(240, len(str(self.docs)) + 120)
        self.paths = storage.Paths(self.out)
        self.paths.ensure()
        backups = self.out / "Backups"
        self.index_csv = storage.CsvFile(self.out / INDEX, INDEX_COLUMNS, backups)
        self.order_csv = None
        self.progress = storage.JsonStore(self.out / "progress.json", backups)
        self.discovery = storage.JsonStore(self.out / "discovery.json", backups)
        self.progress.load()
        self.discovery.load()
        self.docs_by_key = {}

    def saved(self, key: str, date: str, category: str, summary: str) -> Path:
        rec = {"date": date, "category": category, "summary": summary,
               "title": summary, "account": "Brokerage 0001"}
        name = storage.build_pdf_filename(date, summary, "", record=rec)
        path = unique_path(self.docs, name, self.config["max_path_length"])
        body = ("%PDF-1.4\n%% " + key + "\n").encode("ascii")
        path.write_bytes(body)
        self.paths.remember_filed([path])
        self.index_csv.append_rows([{
            "Document Date": date, "Document Title": summary,
            "Document Summary": summary, "Account": "Brokerage 0001",
            "PDF Filename": path.name, "PDF Full Path": str(path),
            "Processing Status": "Completed", "Notes": "",
        }])
        self.progress.update(key, {
            **rec, "pdf_path": str(path), "pdf_filename": path.name,
            "downloaded_ok": True, "state": "Completed",
        })
        self.docs_by_key[key] = body
        return path

    def rename(self, apply_changes: bool = True):
        said = []
        try:
            renaming.run_for(self, apply_changes=apply_changes, say=said.append)
            code = 0
        except SystemExit as stop:
            code = stop.code
        return code, "\n".join(said)

    def pdfs(self) -> dict:
        return {p.read_bytes(): p.relative_to(self.docs).as_posix()
                for p in self.docs.rglob("*.pdf")}

    def assert_ledgers_match(self) -> None:
        rows = storage.CsvFile(self.out / INDEX, INDEX_COLUMNS).read_all()
        self.progress.save()
        on_disk = storage.JsonStore(self.out / "progress.json")
        on_disk.load()
        for key, body in self.docs_by_key.items():
            rec = on_disk.data[key]
            path = Path(rec["pdf_path"])
            assert path.read_bytes() == body, key
            assert rec["pdf_filename"] == path.name
            matching = [r for r in rows if r["PDF Full Path"] == str(path)]
            assert len(matching) == 1, (key, path)
            assert matching[0]["PDF Filename"] == path.name


def test_rename_moves_mapped_kinds_and_prunes_only_truly_empty_years(tmp_path):
    app = _FlatBrokerage(tmp_path)
    # 2023: only a tax doc -> 2023/ should be removed when emptied.
    app.saved("tax-2023", "2023-02-15", "Tax Document", "1099-DIV")
    # 2024: tax doc + .DS_Store -> 2024/ must be kept with .DS_Store intact.
    tax_2024 = app.saved("tax-2024", "2024-02-15", "Tax Document", "1099-DIV")
    ds_store = tax_2024.parent / ".DS_Store"
    ds_store.write_bytes(b"finder-metadata")
    # 2025: statement + tax doc + letter -> 2025/ stays with the statement.
    app.saved("stmt-2025", "2025-01-31", "Statement", "Monthly Statement")
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")
    app.saved("letter-2025", "2025-06-01", "Letter", "Account Notice")

    before = app.pdfs()
    assert before == {
        app.docs_by_key["tax-2023"]: "2023/2023-02-15 Tax Document.pdf",
        app.docs_by_key["tax-2024"]: "2024/2024-02-15 Tax Document.pdf",
        app.docs_by_key["stmt-2025"]: "2025/2025-01-31 Statement.pdf",
        app.docs_by_key["tax-2025"]: "2025/2025-02-15 Tax Document.pdf",
        app.docs_by_key["letter-2025"]: "2025/2025-06-01 Letter.pdf",
    }

    # Enable kind_filename_patterns for Tax Document and Letter.
    storage.set_filename_patterns({
        "filename_pattern": YEARLY,
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": {
            "Tax Document": FLAT_TAX,
            "Letter": FLAT_LETTER,
        },
    })

    # Preview moves nothing and creates no new folders.
    code, said = app.rename(apply_changes=False)
    assert code == 0, said
    assert app.pdfs() == before
    assert not (app.docs / "Tax Documents").exists()
    assert not (app.docs / "Letters").exists()
    assert "4 of them would move to another folder" in said
    assert "Tax Documents/2023-02-15 Tax Document.pdf" in said
    assert "Letters/2025-06-01 Letter.pdf" in said

    # Apply moves only the mapped kinds and updates both ledgers.
    code, said = app.rename(apply_changes=True)
    assert code == 0 and "Renamed 4 file(s)." in said, said
    assert app.pdfs() == {
        app.docs_by_key["tax-2023"]: "Tax Documents/2023-02-15 Tax Document.pdf",
        app.docs_by_key["tax-2024"]: "Tax Documents/2024-02-15 Tax Document.pdf",
        app.docs_by_key["stmt-2025"]: "2025/2025-01-31 Statement.pdf",
        app.docs_by_key["tax-2025"]: "Tax Documents/2025-02-15 Tax Document.pdf",
        app.docs_by_key["letter-2025"]: "Letters/2025-06-01 Letter.pdf",
    }
    app.assert_ledgers_match()

    # Empty folder rules: 2023/ removed, 2024/ kept (.DS_Store), 2025/ kept (statement).
    assert not (app.docs / "2023").exists()
    assert (app.docs / "2024").is_dir()
    assert ds_store.read_bytes() == b"finder-metadata"
    assert (app.docs / "2025").is_dir()

    # Second preview confirms everything is now in place.
    code, said = app.rename(apply_changes=False)
    assert code == 0
    assert "Every file is already named the way this app names them." in said, said


def test_rename_never_overwrites_an_existing_file_in_target_folder(tmp_path):
    app = _FlatBrokerage(tmp_path)
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")

    existing_dir = app.docs / "Tax Documents"
    existing_dir.mkdir()
    existing_file = existing_dir / "2025-02-15 Tax Document.pdf"
    existing_file.write_bytes(b"%PDF-1.4\n%% someone-elses-file\n")

    storage.set_filename_patterns({
        "filename_pattern": YEARLY,
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": {"Tax Document": FLAT_TAX},
    })

    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    # The pre-existing file is untouched.
    assert existing_file.read_bytes() == b"%PDF-1.4\n%% someone-elses-file\n"
    # Our tax document and its ledgers still agree and hold our bytes.
    app.assert_ledgers_match()
