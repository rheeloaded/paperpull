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
    monkeypatch.setattr(sys, "argv", ["testco_docs.py"])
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
    naming.set_kind_filename_patterns({})
    yield
    storage.set_filename_patterns({})
    naming.set_kind_aliases({})
    naming.set_kind_filename_patterns({})


def _load_cfg(tmp_path: Path, kind_patterns=None, *, kind_folders: bool = False,
              **extra) -> dict:
    out = tmp_path / "out"
    docs = tmp_path / "docs"
    out.mkdir(parents=True, exist_ok=True)
    docs.mkdir(parents=True, exist_ok=True)
    cfg = {
        "output_dir": str(out),
        "documents_dir": str(docs),
        "kind_folders": kind_folders,
        "filename_pattern_statements": YEARLY,
    }
    if kind_patterns is not None:
        cfg["kind_filename_patterns"] = kind_patterns
    cfg.update(extra)
    cfg_path = out / "config.json"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    return storage.load_config(cfg_path)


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


def test_existing_plain_pattern_keeps_main_validation(tmp_path):
    """Plain filename_pattern keeps main's validation unchanged, even when a
    folder segment has punctuation cleaned up on save."""
    pat = "Statements: [ {year}]/{date} {kind}"
    assert naming.check(pat) is None
    _load_cfg(tmp_path, None, filename_pattern=pat, kind_folders=False)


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
    ("COM1/{date}", "cannot be used"),
    ("LPT¹/{date}", "cannot be used"),
    ("LPT¹[ {part}]/{date}", "cannot be used"),
    ("CON[ {account}]/{date}", "cannot be used"),
    (".LPT¹{total}/{date} {kind}", "cannot be used"),
    (".CON[ {account}]/{date}", "cannot be used"),
    ("NUL.txt/{date}", "cannot be used"),
    ("Tax\u202eDocs/{date}", "cannot be used"),
    ("T" * (storage.FOLDER_MAX + 1) + "/{date}", "cannot be used"),
    ("Tax:Docs/{date}", "cannot be used"),
    (".hidden/{date}", "cannot be used"),
    ("[Tax Documents]/{date}", "optional section with no field"),
    ("A/B/C/D/{date}", "at most 3 folders deep"),
    ("{{ date }}", "kept for a later template mode"),
])
def test_bad_per_kind_patterns_are_refused(pattern, says):
    problem = naming.check(pattern, allow_fixed_folders=True)
    assert problem and says in problem, problem


def test_fixed_folder_is_refused_when_kind_folders_is_true(tmp_path):
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(tmp_path, {"Tax Document": FLAT_TAX}, kind_folders=True)
    msg = str(stopped.value)
    assert "kind_filename_patterns" in msg
    assert "kind_folders" in msg
    assert "twice" in msg
    assert naming.kind_filename_patterns() == {}


def test_fixed_folder_is_refused_when_kind_folders_is_omitted(tmp_path):
    """kind_folders defaults to true, so omitting it still refuses fixed folders."""
    out = tmp_path / "out"
    docs = tmp_path / "docs"
    out.mkdir()
    docs.mkdir()
    cfg_path = out / "config.json"
    cfg_path.write_text(json.dumps({
        "output_dir": str(out),
        "documents_dir": str(docs),
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": {"Tax Document": FLAT_TAX},
    }), encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        storage.load_config(cfg_path)
    assert "kind_folders" in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


def test_optional_field_beside_fixed_folder_is_refused_when_kind_folders_is_true(tmp_path):
    """An optional field beside a fixed folder collapses to the fixed folder
    on a one-part document, so it must be refused when kind_folders is true."""
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(
            tmp_path,
            {"Tax Document": "Tax Documents[ {part}]/{date}"},
            kind_folders=True,
        )
    assert "kind_folders" in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


def test_one_bad_entry_refuses_the_whole_map(tmp_path):
    """A map with one valid entry and one invalid entry is refused whole."""
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(tmp_path, {
            "Tax Document": FLAT_TAX,
            "Letter": "Letters/{date} {unknown}",
        }, kind_folders=False)
    assert "Entry 2 of kind_filename_patterns" in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


def test_overrides_without_kind_distinction_are_refused_when_kind_folders_is_false(tmp_path):
    """With kind_folders=false, two kinds sharing a pattern that drops {kind}
    (and does not separate them into distinct fixed folders) could land on the
    same path on the same day, so the map must be refused."""
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(tmp_path, {
            "Statement": "{year}/{date:yyyy-mm-dd}",
            "Tax Document": "{year}/{date:yyyy-mm-dd}",
        }, kind_folders=False)
    assert "kind_filename_patterns" in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


def test_override_without_kind_colliding_with_main_pattern_is_refused(tmp_path):
    """Even a single override that drops {kind} without a fixed folder of its
    own can collide with another kind (or an unmapped kind) when kind_folders
    is false."""
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(tmp_path, {
            "Tax Document": "{year}/{date:yyyy-mm-dd}",
        }, kind_folders=False)
    assert "kind_filename_patterns" in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


def test_two_overrides_with_same_fixed_folder_and_no_kind_are_refused(tmp_path):
    """Two kinds given the same fixed folder (case-insensitively) without
    {kind} in the filename would still collide on the same day."""
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(tmp_path, {
            "Statement": "Archive/{date:yyyy-mm-dd}",
            "Tax Document": "archive/{date:yyyy-mm-dd}",
        }, kind_folders=False)
    assert "kind_filename_patterns" in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


def test_override_colliding_with_fallback_pattern_is_refused_when_kind_folders_is_false(tmp_path):
    """With kind_folders=false and fallback '{kind}/{date}', an override of
    'Statement/{date}' for Tax Document collides with unmapped Statements."""
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(
            tmp_path,
            {"Tax Document": "Statement/{date:yyyy-mm-dd}"},
            kind_folders=False,
            filename_pattern="{kind}/{date:yyyy-mm-dd}",
        )
    assert "kind_filename_patterns" in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


def test_filename_pattern_tax_is_not_a_setting(tmp_path):
    """Only kind_filename_patterns overrides by kind; filename_pattern_tax is ignored."""
    _load_cfg(tmp_path, None, filename_pattern_tax=FLAT_TAX)
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-INT", "", record={"category": "Tax Document"},
    )
    assert tax == "2025-01-31 Tax Document.pdf" and folder_of(tax) == "2025"


def test_non_fixed_per_kind_pattern_is_allowed_when_kind_folders_is_true(tmp_path):
    _load_cfg(
        tmp_path,
        {"Tax Document": "{date:yyyy-mm-dd}[ {kind}][ ({part})]"},
        kind_folders=True,
    )
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-DIV", "", record={"category": "Tax Document"},
    )
    assert tax == "2025-01-31 Tax Document.pdf" and folder_of(tax) == ""


@pytest.mark.parametrize("bad_map,says", [
    (["not", "a", "dict"], "not a mapping"),
    ({"Tax Document": "Tax Documents/{date} {merchant}"}, 'no field called "merchant"'),
    ({"Tax Document": 123}, "not text"),
    ({"": FLAT_TAX}, "names no kind"),
    ({"Tax\nDocument": FLAT_TAX}, "control character"),
    ({"Tax Document": "Tax Documents/{date}\n"}, "control character"),
    ({"Tax Document": FLAT_TAX, "tax  document": "{date:yyyy-mm-dd} {summary}"},
     "same kind as entry 1"),
])
def test_bad_kind_filename_patterns_stops_a_run(tmp_path, bad_map, says):
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(tmp_path, bad_map, kind_folders=False)
    assert says in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


def test_identical_duplicate_kind_with_same_pattern_is_accepted(tmp_path):
    _load_cfg(tmp_path, {"Tax Document": FLAT_TAX, "tax document": FLAT_TAX})
    assert naming.kind_filename_pattern_of("Tax Document") == FLAT_TAX


def test_refused_map_still_lets_login_and_diagnose_run(tmp_path, monkeypatch, capsys):
    for flag in ("--login", "--diagnose"):
        monkeypatch.setattr(sys, "argv", ["testco_docs.py", flag])
        _load_cfg(tmp_path, ["not-a-dict"], kind_folders=False)
        assert "not a mapping" in capsys.readouterr().out
        assert naming.kind_filename_patterns() == {}


def test_unused_kind_in_map_does_not_stop_a_run(tmp_path):
    _load_cfg(tmp_path, {"Future Category": "Future/{date:yyyy-mm-dd} {summary}"})
    stmt = storage.build_pdf_filename(
        "2025-01-31", "Monthly Statement", "", record={"category": "Statement"},
    )
    assert stmt == "2025-01-31 Statement.pdf" and folder_of(stmt) == "2025"


def test_app_filing_kinds_by_name_refuses_kind_filename_patterns(tmp_path, monkeypatch):
    """An app that files some kinds by folder name rather than by record
    category (fields_telling_kinds_apart() is None, like Anthem) refuses
    kind_filename_patterns with a clear message."""
    unrouted_spec = AppSpec(
        provider="Healthco",
        project_dir=tmp_path,
        kind=DOCUMENT,
        folders=(
            Folder("eobs", "EOBs"),
            Folder("tax_documents", "Tax Documents"),
            Folder("letters", "Letters"),
            Folder("manual_review", "Manual Review"),
        ),
        routes={"Insurance Document": "eobs", "Tax Document": "tax_documents"},
        default_route="eobs",
    )
    monkeypatch.setattr(storage, "_SPEC", unrouted_spec)
    assert storage.fields_telling_kinds_apart() is None
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(
            tmp_path,
            {"Tax Document": "{date:yyyy-mm-dd} Coverage Form"},
            kind_folders=True,
        )
    msg = str(stopped.value)
    assert "kind_filename_patterns" in msg
    assert "Healthco" in msg
    assert naming.kind_filename_patterns() == {}


# -- naming behavior -----------------------------------------------------------

def test_omitted_kind_filename_patterns_changes_nothing(tmp_path):
    _load_cfg(tmp_path, None)
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-INT", "", record={"category": "Tax Document"},
    )
    stmt = storage.build_pdf_filename(
        "2025-01-31", "Monthly Statement", "", record={"category": "Statement"},
    )
    assert tax == "2025-01-31 Tax Document.pdf" and folder_of(tax) == "2025"
    assert stmt == "2025-01-31 Statement.pdf" and folder_of(stmt) == "2025"


def test_kind_filename_patterns_matches_any_kind_case_insensitively(tmp_path):
    _load_cfg(tmp_path, {
        "  tax   document ": FLAT_TAX,
        "Letter": FLAT_LETTER,
        "Trade Confirmation": "Confirmations/{date:yyyy-mm-dd} {summary}",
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


def test_unmapped_kinds_keep_existing_pattern_fallback_order(tmp_path):
    # 1. filename_pattern wins over filename_pattern_statements for unmapped kinds.
    _load_cfg(
        tmp_path,
        {"Tax Document": FLAT_TAX},
        filename_pattern="{year}/{date:yyyy-mm-dd} {provider} {kind}",
        filename_pattern_statements=YEARLY,
    )
    stmt = storage.build_pdf_filename(
        "2025-01-31", "Monthly Statement", "", record={"category": "Statement"},
    )
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-INT", "", record={"category": "Tax Document"},
    )
    assert stmt == "2025-01-31 Testco Statement.pdf" and folder_of(stmt) == "2025"
    assert tax == "2025-01-31 Tax Document.pdf" and folder_of(tax) == "Tax Documents"

    # 2. Without filename_pattern, filename_pattern_statements is used.
    _load_cfg(tmp_path, {"Tax Document": FLAT_TAX}, filename_pattern_statements=YEARLY)
    stmt = storage.build_pdf_filename(
        "2025-01-31", "Monthly Statement", "", record={"category": "Statement"},
    )
    assert stmt == "2025-01-31 Statement.pdf" and folder_of(stmt) == "2025"

    # 3. With neither set (under kind_folders=True), the built-in default is used.
    _load_cfg(
        tmp_path,
        {"Tax Document": "{date:yyyy-mm-dd} {summary}"},
        kind_folders=True,
        filename_pattern_statements="",
    )
    stmt = storage.build_pdf_filename(
        "2025-01-31", "Monthly Statement", "", record={"category": "Statement"},
    )
    assert stmt == "2025-01-31 Testco Monthly Statement.pdf" and folder_of(stmt) == ""


def test_kind_filename_patterns_works_with_kind_aliases(tmp_path):
    _load_cfg(
        tmp_path,
        {"Tax Document": FLAT_TAX},
        kind_aliases={"Tax Document": "Tax"},
    )
    tax = storage.build_pdf_filename(
        "2025-01-31", "1099-INT", "", record={"category": "Tax Document"},
    )
    assert tax == "2025-01-31 Tax.pdf"
    assert folder_of(tax) == "Tax Documents"


def test_receipt_apps_can_also_override_by_kind(tmp_path, monkeypatch):
    receipt_spec = AppSpec(provider="Shopco", project_dir=tmp_path, kind=RECEIPT)
    monkeypatch.setattr(storage, "_SPEC", receipt_spec)
    _load_cfg(
        tmp_path,
        {"Invoice": "Invoices/{date:yyyy-mm-dd} {summary}"},
        filename_pattern_statements="",
    )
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
        self.cfg_path = self.out / "config.json"
        self._write_and_load({})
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

    def _write_and_load(self, kind_patterns: dict) -> None:
        cfg = {
            "output_dir": str(self.out),
            "documents_dir": str(self.docs),
            "kind_folders": False,
            "filename_pattern": YEARLY,
            "filename_pattern_statements": YEARLY,
        }
        if kind_patterns:
            cfg["kind_filename_patterns"] = kind_patterns
        self.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        self.config = storage.load_config(self.cfg_path)
        self.config["max_path_length"] = max(240, len(str(self.docs)) + 120)

    def set_kind_patterns(self, kind_patterns: dict) -> None:
        self._write_and_load(kind_patterns)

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
    app.set_kind_patterns({
        "Tax Document": FLAT_TAX,
        "Letter": FLAT_LETTER,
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

    app.set_kind_patterns({"Tax Document": FLAT_TAX})

    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    # The pre-existing file is untouched.
    assert existing_file.read_bytes() == b"%PDF-1.4\n%% someone-elses-file\n"
    # Our tax document and its ledgers still agree and hold our bytes.
    app.assert_ledgers_match()


def test_rename_keeps_preexisting_empty_year_and_finder_icon_folders(tmp_path):
    """Only folders emptied by the rename itself are removed; a pre-existing
    empty folder and a folder holding a Finder Icon\\r file are left alone."""
    app = _FlatBrokerage(tmp_path)
    # 2021/ was already empty before rename ran -> must NOT be removed.
    preexisting_empty = app.docs / "2021"
    preexisting_empty.mkdir()
    # 2023/ holds only a tax doc -> removed when rename empties it.
    app.saved("tax-2023", "2023-02-15", "Tax Document", "1099-DIV")
    # 2022/ holds a tax doc + Finder Icon\r (on POSIX where \r is valid in names).
    icon_file = None
    if sys.platform != "win32":
        tax_2022 = app.saved("tax-2022", "2022-02-15", "Tax Document", "1099-DIV")
        icon_file = tax_2022.parent / "Icon\r"
        icon_file.write_bytes(b"finder-icon")

    # Include an unused kind in the map to verify it does not block rename.
    app.set_kind_patterns({
        "Tax Document": FLAT_TAX,
        "Unused Future Kind": "Future/{date:yyyy-mm-dd} {summary}",
    })

    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    app.assert_ledgers_match()
    assert preexisting_empty.is_dir(), "a folder already empty before rename stays"
    assert not (app.docs / "2023").exists(), "a folder emptied by rename goes"
    if icon_file is not None:
        assert (app.docs / "2022").is_dir()
        assert icon_file.read_bytes() == b"finder-icon"


def test_rename_rolls_back_tax_move_when_index_cannot_be_written(tmp_path, monkeypatch):
    """A file moves only when its record and the index move with it."""
    app = _FlatBrokerage(tmp_path)
    app.saved("tax-2023", "2023-02-15", "Tax Document", "1099-DIV")
    app.saved("letter-2023", "2023-03-01", "Letter", "Account Notice")
    before = app.pdfs()

    app.set_kind_patterns({
        "Tax Document": FLAT_TAX,
        "Letter": FLAT_LETTER,
    })

    real = storage.atomic_write_text

    def refuse(path, text, encoding="utf-8", **how):
        if Path(path).name == INDEX:
            raise PermissionError("%s stayed locked." % path)
        return real(path, text, encoding, **how)

    monkeypatch.setattr(storage, "atomic_write_text", refuse)
    monkeypatch.setattr("time.sleep", lambda *_a, **_kw: None)
    monkeypatch.setattr(storage, "free_to_write", lambda *_a, **_kw: True)
    monkeypatch.setattr(renaming, "free_to_write", lambda *_a, **_kw: True)

    code, said = app.rename(apply_changes=True)
    assert code == 1, said
    assert "every file was put back under the name it had" in said, said
    assert app.pdfs() == before
    assert not (app.docs / "Letters").exists(), "a new folder made for nothing goes"
    monkeypatch.setattr(storage, "atomic_write_text", real)
    app.assert_ledgers_match()


def test_rename_after_changing_override_moves_to_root_not_inside_old_kind_folder(tmp_path):
    """With kind_folders=false, a file saved under Tax Documents/{date} {kind}
    must move to Tax Forms/ at the documents root when the override changes to
    Tax Forms/{date} {kind}, NOT to Tax Documents/Tax Forms/."""
    app = _FlatBrokerage(tmp_path)
    app.set_kind_patterns({"Tax Document": FLAT_TAX})
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")
    assert app.pdfs() == {
        app.docs_by_key["tax-2025"]: "Tax Documents/2025-02-15 Tax Document.pdf",
    }

    # Change the override from Tax Documents/... to Tax Forms/...
    app.set_kind_patterns({
        "Tax Document": "Tax Forms/{date:yyyy-mm-dd}[ {kind}][ ({part})]",
    })

    code, said = app.rename(apply_changes=False)
    assert code == 0, said
    assert "Tax Documents/Tax Forms/" not in said, said

    code, said = app.rename(apply_changes=True)
    assert code == 0 and "Renamed 1 file(s)." in said, said
    assert app.pdfs() == {
        app.docs_by_key["tax-2025"]: "Tax Forms/2025-02-15 Tax Document.pdf",
    }
    assert not (app.docs / "Tax Documents" / "Tax Forms").exists()
    app.assert_ledgers_match()


def test_move_documents_preserves_fixed_folder_with_subfolders_when_kind_folders_is_false(
    tmp_path, monkeypatch
):
    """With kind_folders=false and 'Tax Documents/{year}/{date} {kind}',
    moving the archive to a new documents_dir must preserve 'Tax Documents/2025/'
    rather than dropping 'Tax Documents/'."""
    tax_yearly = "Tax Documents/{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
    app = _FlatBrokerage(tmp_path)
    app.set_kind_patterns({"Tax Document": tax_yearly})
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")
    app.saved("stmt-2025", "2025-01-31", "Statement", "Monthly Statement")
    assert app.pdfs() == {
        app.docs_by_key["tax-2025"]: "Tax Documents/2025/2025-02-15 Tax Document.pdf",
        app.docs_by_key["stmt-2025"]: "2025/2025-01-31 Statement.pdf",
    }

    # Record the old flat documents folder, then point documents_dir at a new folder.
    app.paths.remember_documents()
    new_docs = tmp_path / "new_docs"
    new_docs.mkdir()
    cfg = {
        "output_dir": str(app.out),
        "documents_dir": str(new_docs),
        "kind_folders": False,
        "filename_pattern": YEARLY,
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": {"Tax Document": tax_yearly},
    }
    app.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    app.config = storage.load_config(app.cfg_path)
    app.config["max_path_length"] = max(240, len(str(new_docs)) + 120)
    app.paths = storage.Paths(app.out)

    monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")
    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    moved = {p.read_bytes(): p.relative_to(new_docs).as_posix()
             for p in new_docs.rglob("*.pdf")}
    assert moved == {
        app.docs_by_key["tax-2025"]: "Tax Documents/2025/2025-02-15 Tax Document.pdf",
        app.docs_by_key["stmt-2025"]: "2025/2025-01-31 Statement.pdf",
    }
    app.assert_ledgers_match()
