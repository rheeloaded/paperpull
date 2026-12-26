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
    ("CON.{year}/{date} {summary}", "cannot be used"),
    ("CON {year}/{date} {summary}", "cannot be used"),
    ("[LPT¹.{year}]/{date}", "cannot be used"),
    ("[CON.{year}]/{date}", "cannot be used"),
    ("[" * 50 + "{date}" + "]" * 50, "nested too deeply"),
    ("[" * 2000 + "{date}" + "]" * 2000, "nested too deeply"),
    ("COM1/{date}", "cannot be used"),
    ("LPT¹/{date}", "cannot be used"),
    ("LPT¹[ {part}]/{date}", "cannot be used"),
    ("CON[ {account}]/{date}", "cannot be used"),
    (".LPT¹{total}/{date} {kind}", "cannot be used"),
    (".CON[ {account}]/{date}", "cannot be used"),
    ("[LPT¹][ {part}]/{date}", "optional section with no field"),
    ("[..][ {part}]/{date}", "optional section with no field"),
    ("[Tax\u202eDocs][ {part}]/{date}", "optional section with no field"),
    ("[{account} \u202e]/{date}", "invisible character"),
    ("NUL.txt/{date}", "cannot be used"),
    ("Tax\u202eDocs/{date}", "invisible character"),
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
    for pat in ("Tax Documents[ {part}]/{date}", "[Tax Documents][ {part}]/{date}"):
        with pytest.raises(SystemExit) as stopped:
            _load_cfg(tmp_path, {"Tax Document": pat}, kind_folders=True)
        assert "kind_filename_patterns" in str(stopped.value)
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

    # Even if one of the two carries {kind}, the other (without {kind}) could
    # still collide with it in the shared fixed folder.
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(tmp_path, {
            "Statement": "Shared/{date:yyyy-mm-dd} {kind}",
            "Tax Document": "Shared/{date:yyyy-mm-dd} {summary}",
        }, kind_folders=False)
    assert "kind_filename_patterns" in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


def test_override_colliding_with_fallback_pattern_is_refused_when_kind_folders_is_false(tmp_path):
    """With kind_folders=false, any override that drops {kind} (including
    'Statement/{date}' or '2025/{date} Statement' against '{year}/{date} {kind}')
    could collide with another kind and must be refused."""
    for fallback, pat in (
        ("{kind}/{date:yyyy-mm-dd}", "Statement/{date:yyyy-mm-dd}"),
        ("{account}/{kind}/{date:yyyy-mm-dd}", "Statement/{date:yyyy-mm-dd}"),
        ("{year}/{date:yyyy-mm-dd} {kind}", "2025/{date:yyyy-mm-dd} Statement"),
    ):
        with pytest.raises(SystemExit) as stopped:
            _load_cfg(
                tmp_path,
                {"Tax Document": pat},
                kind_folders=False,
                filename_pattern=fallback,
            )
        assert "kind_filename_patterns" in str(stopped.value)
        assert naming.kind_filename_patterns() == {}


def test_refusal_message_never_echoes_private_folder_text(tmp_path):
    """An invalid override's folder text may contain private words (such as a
    trust name or account number), so the refusal message must not echo it."""
    secret = "Bramblewick Trust 998877"
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(
            tmp_path,
            {"Tax Document": f"{secret}:/{{date}} {{kind}}"},
            kind_folders=False,
        )
    msg = str(stopped.value)
    assert "Entry 1 of kind_filename_patterns" in msg
    assert secret not in msg
    assert "998877" not in msg


def test_override_colliding_with_other_document_fallback_is_refused(tmp_path, monkeypatch):
    """Apps with default_route='other_documents' (like Fidelity/Wealthfront)
    can file 'Other Document' via fallback '{kind}/{date}', so an override of
    'Other Document/{date}' for Tax Document must be refused."""
    spec_with_other = AppSpec(
        provider="Brokerco",
        project_dir=tmp_path,
        kind=DOCUMENT,
        folders=(
            Folder("statements", "Statements"),
            Folder("tax_documents", "Tax Documents"),
            Folder("other_documents", "Other Documents"),
            Folder("manual_review", "Manual Review"),
        ),
        routes={"Statement": "statements", "Tax Document": "tax_documents"},
        default_route="other_documents",
    )
    monkeypatch.setattr(storage, "_SPEC", spec_with_other)
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(
            tmp_path,
            {"Tax Document": "Other Document/{date:yyyy-mm-dd}"},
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
    _load_cfg(tmp_path, {"Future Category": "Future/{date:yyyy-mm-dd} {kind} {summary}"})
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
        "Trade Confirmation": "Confirmations/{date:yyyy-mm-dd} {kind} {summary}",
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
    assert confirm == "2025-05-12 Trade Confirmation Buy Order.pdf" and folder_of(confirm) == "Confirmations"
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


def test_receipt_apps_refuse_kind_filename_patterns(tmp_path, monkeypatch):
    """Receipt apps (including those needing {type} such as Costco/Target)
    refuse kind_filename_patterns with a clear message."""
    receipt_spec = AppSpec(
        provider="Shopco",
        project_dir=tmp_path,
        kind=RECEIPT,
        folders=(
            Folder("online", "Online"),
            Folder("in_store", "In-Store"),
            Folder("manual_review", "Manual Review"),
        ),
        routes={"Online": "online", "In-Store": "in_store"},
        default_route="online",
    )
    monkeypatch.setattr(storage, "_SPEC", receipt_spec)
    with pytest.raises(SystemExit) as stopped:
        _load_cfg(
            tmp_path,
            {"Receipt": "Receipts/{date:yyyy-mm-dd} {summary}"},
            kind_folders=False,
            filename_pattern_receipts="{type}/{date:yyyy-mm-dd} {summary}",
            filename_pattern_statements="",
        )
    assert "kind_filename_patterns" in str(stopped.value)
    assert "Shopco" in str(stopped.value)
    assert naming.kind_filename_patterns() == {}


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
        "Unused Future Kind": "Future/{date:yyyy-mm-dd} {kind} {summary}",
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


def test_move_after_changing_override_still_preserves_old_documents_folder_path(
    tmp_path, monkeypatch
):
    """With a tax form saved under Tax Documents/2025/ and the override changed
    to Tax Documents/{date} {kind}, Move must keep Tax Documents/2025/ rather
    than dropping Tax Documents/."""
    tax_yearly = "Tax Documents/{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
    app = _FlatBrokerage(tmp_path)
    app.set_kind_patterns({"Tax Document": tax_yearly})
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")
    assert app.pdfs() == {
        app.docs_by_key["tax-2025"]: "Tax Documents/2025/2025-02-15 Tax Document.pdf",
    }

    # Change override to drop {year}, then Move to a new documents_dir.
    app.paths.remember_documents()
    new_docs = tmp_path / "new_docs"
    new_docs.mkdir()
    cfg = {
        "output_dir": str(app.out),
        "documents_dir": str(new_docs),
        "kind_folders": False,
        "filename_pattern": YEARLY,
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": {"Tax Document": FLAT_TAX},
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
    }
    app.assert_ledgers_match()


def test_rename_without_kind_filename_patterns_matches_main_on_flat_kind_folder(tmp_path, monkeypatch):
    """When kind_filename_patterns is NOT set, Rename must keep main's exact
    placement behavior (e.g. a flat Costco archive with Online/2026-01-01...
    renamed under {year}/{date} {type} {summary} stays inside Online/2026/)."""
    receipt_spec = AppSpec(
        provider="Shopco",
        project_dir=tmp_path,
        kind=RECEIPT,
        folders=(
            Folder("online", "Online"),
            Folder("in_store", "In-Store"),
            Folder("manual_review", "Manual Review"),
        ),
        routes={"Online": "online", "In-Store": "in_store"},
        default_route="online",
    )
    monkeypatch.setattr(storage, "_SPEC", receipt_spec)
    out = tmp_path / "out"
    docs = tmp_path / "docs"
    out.mkdir()
    docs.mkdir()
    cfg_path = out / "config.json"
    cfg = {
        "output_dir": str(out),
        "documents_dir": str(docs),
        "kind_folders": False,
        "filename_pattern": "{type}/{date:yyyy-mm-dd} {summary}",
    }
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    config = storage.load_config(cfg_path)
    config["max_path_length"] = max(240, len(str(docs)) + 120)
    paths = storage.Paths(out)
    paths.ensure()
    backups = out / "Backups"
    cols = [
        "Purchase Date", "Document Type", "Purchase Type", "Summary",
        "Order or Receipt Number", "PDF Filename", "PDF Full Path",
        "Processing Status", "Notes",
    ]
    index_csv = storage.CsvFile(out / "Shopco Receipt Index.csv", cols, backups)
    progress = storage.JsonStore(out / "progress.json", backups)
    discovery = storage.JsonStore(out / "discovery.json", backups)
    progress.load()
    discovery.load()

    rec = {"purchase_date": "2026-01-15", "purchase_type": "Online",
           "document_type": "Receipt", "summary": "Groceries", "order_number": "1001"}
    name = storage.build_pdf_filename("2026-01-15", "Groceries", "Receipt", record=rec)
    saved = unique_path(docs, name, config["max_path_length"])
    body = b"%PDF-1.4\n%% shopco-1001\n"
    saved.write_bytes(body)
    paths.remember_filed([saved])
    index_csv.append_rows([{
        "Purchase Date": "2026-01-15", "Document Type": "Receipt",
        "Purchase Type": "Online", "Summary": "Groceries",
        "Order or Receipt Number": "1001", "PDF Filename": saved.name,
        "PDF Full Path": str(saved), "Processing Status": "Completed", "Notes": "",
    }])
    progress.update("1001", {
        **rec, "pdf_path": str(saved), "pdf_filename": saved.name,
        "downloaded_ok": True, "state": "Completed",
    })

    # Now change main pattern (still NO kind_filename_patterns).
    cfg["filename_pattern"] = "{year}/{date:yyyy-mm-dd} {type} {summary}"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    config = storage.load_config(cfg_path)
    config["max_path_length"] = max(240, len(str(docs)) + 120)

    class _ShopApp:
        pass

    shop = _ShopApp()
    shop.config = config
    shop.paths = paths
    shop.index_csv = index_csv
    shop.order_csv = None
    shop.progress = progress
    shop.discovery = discovery

    said = []
    renaming.run_for(shop, apply_changes=True, say=said.append)
    pdfs = {p.read_bytes(): p.relative_to(docs).as_posix() for p in docs.rglob("*.pdf")}
    assert pdfs == {body: "Online/2026/2026-01-15 Online Groceries.pdf"}, said


def test_rename_applies_override_to_older_copy_using_index_category_column(tmp_path):
    """An older copy whose progress.json record points to a newer copy (so
    record_for returns {}) still gets its kind_filename_patterns override from
    the index CSV's Category column (e.g. Fidelity's index)."""
    app = _FlatBrokerage(tmp_path)
    cols = ["Category"] + INDEX_COLUMNS
    app.index_csv = storage.CsvFile(app.out / INDEX, cols, app.out / "Backups")

    # Save an older copy in 2025/ and a newer copy in 2025/ for the same key.
    old_dir = app.docs / "2025"
    old_dir.mkdir(parents=True, exist_ok=True)
    old_path = old_dir / "2025-02-15 Tax Document (1).pdf"
    new_path = old_dir / "2025-02-15 Tax Document.pdf"
    old_body = b"%PDF-1.4\n%% older-tax-copy\n"
    new_body = b"%PDF-1.4\n%% newer-tax-copy\n"
    old_path.write_bytes(old_body)
    new_path.write_bytes(new_body)
    app.paths.remember_filed([old_path, new_path])

    app.index_csv.append_rows([
        {
            "Category": "Tax Document",
            "Document Date": "2025-02-15", "Document Title": "1099-DIV",
            "Document Summary": "1099-DIV", "Account": "Brokerage 0001",
            "PDF Filename": old_path.name, "PDF Full Path": str(old_path),
            "Processing Status": "Completed", "Notes": "",
        },
        {
            "Category": "Tax Document",
            "Document Date": "2025-02-15", "Document Title": "1099-DIV",
            "Document Summary": "1099-DIV", "Account": "Brokerage 0001",
            "PDF Filename": new_path.name, "PDF Full Path": str(new_path),
            "Processing Status": "Completed", "Notes": "",
        },
    ])
    # progress.json only points to the newer copy (just like after --redownload).
    app.progress.update("tax-2025", {
        "date": "2025-02-15", "category": "Tax Document", "summary": "1099-DIV",
        "title": "1099-DIV", "account": "Brokerage 0001",
        "pdf_path": str(new_path), "pdf_filename": new_path.name,
        "downloaded_ok": True, "state": "Completed",
    })

    app.set_kind_patterns({"Tax Document": FLAT_TAX})
    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    pdfs = app.pdfs()
    # Both the newer copy AND the older copy must move into Tax Documents/.
    assert pdfs[new_body].startswith("Tax Documents/2025-02-15 Tax Document"), pdfs
    assert pdfs[old_body].startswith("Tax Documents/2025-02-15 Tax Document"), pdfs


def test_same_folder_move_leaves_pattern_folder_alone_after_first_folder_changes(
    tmp_path, monkeypatch
):
    """With kind_folders=false, a tax form saved under Tax Documents/2025/ must
    not have Tax Documents/ stripped by a same-folder Move after the override's
    first folder changes to Tax Forms/."""
    tax_yearly = "Tax Documents/{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
    app = _FlatBrokerage(tmp_path)
    app.set_kind_patterns({"Tax Document": tax_yearly})
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")
    app.paths.remember_documents()
    before = app.pdfs()
    assert before == {
        app.docs_by_key["tax-2025"]: "Tax Documents/2025/2025-02-15 Tax Document.pdf",
    }

    # Change override's first folder from Tax Documents/ to Tax Forms/, then run Move.
    app.set_kind_patterns({
        "Tax Document": "Tax Forms/{date:yyyy-mm-dd}[ {kind}][ ({part})]",
    })
    monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")
    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    # Move must leave the existing Tax Documents/2025/ path alone (not drop Tax Documents/).
    assert app.pdfs() == before
    app.assert_ledgers_match()


def test_removing_last_override_moves_file_back_to_fallback_layout(tmp_path):
    """Removing kind_filename_patterns completely must let Rename move a tax
    form from Tax Documents/ back to the fallback {year}/ layout."""
    app = _FlatBrokerage(tmp_path)
    app.set_kind_patterns({"Tax Document": FLAT_TAX})
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")
    assert app.pdfs() == {
        app.docs_by_key["tax-2025"]: "Tax Documents/2025-02-15 Tax Document.pdf",
    }

    # Remove kind_filename_patterns completely.
    app.set_kind_patterns({})
    code, said = app.rename(apply_changes=True)
    assert code == 0 and "Renamed 1 file(s)." in said, said
    assert app.pdfs() == {
        app.docs_by_key["tax-2025"]: "2025/2025-02-15 Tax Document.pdf",
    }
    app.assert_ledgers_match()


def test_rename_keeps_account_folder_for_older_copy_when_override_is_active(tmp_path):
    """After a redownload on an app using {account} in its pattern (e.g. Schwab),
    an older copy whose progress.json points to the newer copy must keep its
    <account>/ folder instead of dropping straight under Statements/."""
    app = _FlatBrokerage(tmp_path)
    cols = ["Category"] + INDEX_COLUMNS
    app.index_csv = storage.CsvFile(app.out / INDEX, cols, app.out / "Backups")

    acct = "Brokerage 0001"
    acct_dir = app.docs / acct
    acct_dir.mkdir(parents=True, exist_ok=True)
    old_path = acct_dir / "2025-01-31 Statement (1).pdf"
    new_path = acct_dir / "2025-01-31 Statement.pdf"
    old_body = b"%PDF-1.4\n%% older-stmt-copy\n"
    new_body = b"%PDF-1.4\n%% newer-stmt-copy\n"
    old_path.write_bytes(old_body)
    new_path.write_bytes(new_body)
    app.paths.remember_filed([old_path, new_path])

    app.index_csv.append_rows([
        {
            "Category": "Statement",
            "Document Date": "2025-01-31", "Document Title": "Monthly Statement",
            "Document Summary": "Monthly Statement", "Account": acct,
            "PDF Filename": old_path.name, "PDF Full Path": str(old_path),
            "Processing Status": "Completed", "Notes": "",
        },
        {
            "Category": "Statement",
            "Document Date": "2025-01-31", "Document Title": "Monthly Statement",
            "Document Summary": "Monthly Statement", "Account": acct,
            "PDF Filename": new_path.name, "PDF Full Path": str(new_path),
            "Processing Status": "Completed", "Notes": "",
        },
    ])
    app.progress.update("stmt-2025", {
        "date": "2025-01-31", "category": "Statement", "summary": "Monthly Statement",
        "title": "Monthly Statement", "account": acct,
        "pdf_path": str(new_path), "pdf_filename": new_path.name,
        "downloaded_ok": True, "state": "Completed",
    })

    cfg = {
        "output_dir": str(app.out),
        "documents_dir": str(app.docs),
        "kind_folders": False,
        "filename_pattern": "{account}/{date:yyyy-mm-dd}[ {kind}][ ({part})]",
        "kind_filename_patterns": {"Tax Document": FLAT_TAX},
    }
    app.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    app.config = storage.load_config(app.cfg_path)
    app.config["max_path_length"] = max(240, len(str(app.docs)) + 120)

    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    pdfs = app.pdfs()
    assert pdfs[new_body].startswith(f"{acct}/2025-01-31 Statement"), pdfs
    assert pdfs[old_body].startswith(f"{acct}/2025-01-31 Statement"), pdfs


def test_move_after_removing_last_override_keeps_pattern_folder(tmp_path, monkeypatch):
    """Save a tax form under Tax Documents/2025/, remove kind_filename_patterns,
    and run Move with kind_folders=false: Move must keep Tax Documents/2025/
    rather than dropping Tax Documents/."""
    tax_yearly = "Tax Documents/{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
    app = _FlatBrokerage(tmp_path)
    app.set_kind_patterns({"Tax Document": tax_yearly})
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")
    app.paths.remember_documents()
    before = app.pdfs()
    assert before == {
        app.docs_by_key["tax-2025"]: "Tax Documents/2025/2025-02-15 Tax Document.pdf",
    }

    # Remove kind_filename_patterns completely, then run same-folder Move.
    app.set_kind_patterns({})
    monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")
    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    assert app.pdfs() == before
    app.assert_ledgers_match()


def test_rename_after_removing_last_override_keeps_account_and_kind_for_older_copy(tmp_path):
    """With fallback '{account}/{year}/{date} {kind}' after kind_filename_patterns
    is removed, an older copy whose progress.json points to a newer copy must
    keep its <account>/ folder and {kind} from the index row."""
    app = _FlatBrokerage(tmp_path)
    cols = ["Category"] + INDEX_COLUMNS
    app.index_csv = storage.CsvFile(app.out / INDEX, cols, app.out / "Backups")

    acct = "Brokerage 0001"
    tax_dir = app.docs / "Tax Documents"
    tax_dir.mkdir(parents=True, exist_ok=True)
    old_path = tax_dir / "2025-02-15 Tax Document (1).pdf"
    new_path = tax_dir / "2025-02-15 Tax Document.pdf"
    old_body = b"%PDF-1.4\n%% older-tax-after-removal\n"
    new_body = b"%PDF-1.4\n%% newer-tax-after-removal\n"
    old_path.write_bytes(old_body)
    new_path.write_bytes(new_body)
    app.paths.remember_filed([old_path, new_path])

    app.index_csv.append_rows([
        {
            "Category": "Tax Document",
            "Document Date": "2025-02-15", "Document Title": "1099-DIV",
            "Document Summary": "1099-DIV", "Account": acct,
            "PDF Filename": old_path.name, "PDF Full Path": str(old_path),
            "Processing Status": "Completed", "Notes": "",
        },
        {
            "Category": "Tax Document",
            "Document Date": "2025-02-15", "Document Title": "1099-DIV",
            "Document Summary": "1099-DIV", "Account": acct,
            "PDF Filename": new_path.name, "PDF Full Path": str(new_path),
            "Processing Status": "Completed", "Notes": "",
        },
    ])
    app.progress.update("tax-2025", {
        "date": "2025-02-15", "category": "Tax Document", "summary": "1099-DIV",
        "title": "1099-DIV", "account": acct,
        "pdf_path": str(new_path), "pdf_filename": new_path.name,
        "downloaded_ok": True, "state": "Completed",
    })

    # kind_filename_patterns removed; fallback uses {account}/{year}/{date} {kind}.
    cfg = {
        "output_dir": str(app.out),
        "documents_dir": str(app.docs),
        "kind_folders": False,
        "filename_pattern": "{account}/{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]",
    }
    app.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    app.config = storage.load_config(app.cfg_path)
    app.config["max_path_length"] = max(240, len(str(app.docs)) + 120)

    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    pdfs = app.pdfs()
    assert pdfs[new_body].startswith(f"{acct}/2025/2025-02-15 Tax Document"), pdfs
    assert pdfs[old_body].startswith(f"{acct}/2025/2025-02-15 Tax Document"), pdfs


def test_move_archive_up_to_parent_folder_moves_files_out_of_child_archive(
    tmp_path, monkeypatch
):
    """Changing documents_dir from /docs/Archive up to /docs with an override
    active must move /docs/Archive/Tax Documents/2025/... to
    /docs/Tax Documents/2025/... instead of thinking it is already in /docs."""
    tax_yearly = "Tax Documents/{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
    app = _FlatBrokerage(tmp_path)
    parent_docs = app.docs
    child_archive = parent_docs / "Archive"
    child_archive.mkdir(parents=True)
    # Point initial documents_dir at /docs/Archive.
    app.docs = child_archive
    cfg = {
        "output_dir": str(app.out),
        "documents_dir": str(child_archive),
        "kind_folders": False,
        "filename_pattern": YEARLY,
        "filename_pattern_statements": YEARLY,
        "kind_filename_patterns": {"Tax Document": tax_yearly},
    }
    app.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    app.config = storage.load_config(app.cfg_path)
    app.config["max_path_length"] = max(240, len(str(child_archive)) + 120)
    app.paths = storage.Paths(app.out)
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")
    app.saved("stmt-2025", "2025-01-31", "Statement", "Monthly Statement")
    app.paths.remember_documents()

    # Now change documents_dir UP to the parent folder /docs.
    cfg["documents_dir"] = str(parent_docs)
    app.cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    app.config = storage.load_config(app.cfg_path)
    app.config["max_path_length"] = max(240, len(str(parent_docs)) + 120)
    app.paths = storage.Paths(app.out)

    monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")
    code, said = app.rename(apply_changes=True)
    assert code == 0, said
    moved = {p.read_bytes(): p.relative_to(parent_docs).as_posix()
             for p in parent_docs.rglob("*.pdf")}
    assert moved == {
        app.docs_by_key["tax-2025"]: "Tax Documents/2025/2025-02-15 Tax Document.pdf",
        app.docs_by_key["stmt-2025"]: "2025/2025-01-31 Statement.pdf",
    }
    app.assert_ledgers_match()


@pytest.mark.parametrize("operation", [
    "rename", "same-folder move", "move elsewhere", "move elsewhere after pattern change",
])
def test_a_pattern_folder_that_was_a_flat_root_keeps_its_place(tmp_path, monkeypatch, operation):
    app = _FlatBrokerage(tmp_path)
    docs = app.docs
    app.docs = docs / "Archive"
    app.set_kind_patterns({})
    app.paths = storage.Paths(app.out)
    app.saved("stmt-2025", "2025-01-31", "Statement", "Monthly Statement")
    app.paths.remember_documents()

    app.docs = docs
    tax_yearly = "Archive/{year}/{date:yyyy-mm-dd}[ {kind}][ ({part})]"
    app.set_kind_patterns({"Tax Document": tax_yearly})
    app.paths = storage.Paths(app.out)
    app.saved("tax-2025", "2025-02-15", "Tax Document", "1099-DIV")
    app.paths.remember_documents()
    tax_path = "Archive/2025/2025-02-15 Tax Document.pdf"
    statement_path = "2025/2025-01-31 Statement.pdf"
    assert app.pdfs() == {
        app.docs_by_key["tax-2025"]: tax_path,
        app.docs_by_key["stmt-2025"]: "Archive/" + statement_path,
    }

    elsewhere = operation.startswith("move elsewhere")
    if elsewhere:
        app.docs = tmp_path / "Elsewhere"
    if operation != "move elsewhere":
        tax_yearly = tax_yearly.replace("Archive", "Tax Forms")
    app.set_kind_patterns({"Tax Document": tax_yearly})
    app.paths = storage.Paths(app.out)
    if operation == "rename":
        storage.set_filename_patterns({
            "filename_pattern": YEARLY.replace("{year}/", "{year}/{account}/"),
        })
    else:
        monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")

    code, said = app.rename()
    assert code == 0, said
    if operation == "rename":
        tax_path = tax_path.replace("Archive", "Tax Forms")
        statement_path = "Archive/2025/Brokerage 0001/2025-01-31 Statement.pdf"
    assert app.pdfs() == {
        app.docs_by_key["tax-2025"]: tax_path,
        app.docs_by_key["stmt-2025"]: statement_path,
    }
    if elsewhere:
        assert not list(docs.rglob("*.pdf"))
    app.assert_ledgers_match()
