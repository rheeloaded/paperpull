"""kind_aliases, the name {kind} renders for each kind (#300).

    "filename_pattern": "{account}/{year}/{kind}/{date} {summary}",
    "kind_aliases": {
        "Statement": "Kontoauszüge",
        "Tax Document": "Steuerbescheinigungen"
    }

The map is read at load_config and applied where build_pdf_filename builds
a name, so a download and Rename name a file alike, while the record keeps
its category. A map that cannot be used whole stops a run that may save or
move a document, each entry said by its place. Every app's own download
and Rename under an alias is held by the census
test_every_app_names_a_kind_by_its_alias.py.

Every folder here is a throwaway one under tmp_path, and every name is
made up.
"""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import naming, storage  # noqa: E402

DATE = "2026-09-12"
PATTERN = "{kind}/{date:yyyy-mm-dd} {provider} {summary}"
GERMAN = {"Statement": "Kontoauszüge", "Tax Document": "Steuerbescheinigungen",
          "Other Document": "Sonstige Dokumente"}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["testco_docs.py"])
    storage.set_filename_patterns({})
    naming.set_kind_aliases({})
    yield
    storage.set_filename_patterns({})
    naming.set_kind_aliases({})


def load(tmp_path, kinds=None, **settings):
    cfg = {"output_dir": str(tmp_path / "out"), "filename_pattern": PATTERN}
    if kinds is not None:
        cfg["kind_aliases"] = kinds
    cfg.update(settings)
    folder = tmp_path / "app"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return storage.load_config(path)


def named(category, document_type="") -> str:
    name = storage.build_pdf_filename(DATE, "Monthly Statement", document_type,
                                      record={"date": DATE, "category": category})
    return "%s/%s" % (name.folder, name) if name.folder else str(name)


# -- what {kind} renders ------------------------------------------------------------

def test_an_alias_names_the_kinds_folder(tmp_path):
    load(tmp_path, GERMAN)
    assert named("Statement").startswith("Kontoauszüge/")
    assert named("Tax Document").startswith("Steuerbescheinigungen/")
    assert named("Other Document").startswith("Sonstige Dokumente/")


def test_a_kind_is_compared_without_case_or_extra_spaces(tmp_path):
    load(tmp_path, {"  tax   DOCUMENT ": "Steuer"})
    assert named("Tax Document").startswith("Steuer/")


def test_a_kind_the_map_leaves_out_keeps_its_name(tmp_path):
    load(tmp_path, {"Statement": "Kontoauszüge"})
    assert named("Tax Document").startswith("Tax Document/")


def test_with_no_map_every_name_is_what_it_was(tmp_path):
    load(tmp_path)
    assert named("Statement").startswith("Statement/")


def test_the_default_pattern_names_the_kind_the_app_passed_by_its_alias(tmp_path):
    """The usual names carry the kind the app passed, Tax Document say, and
    Rename passes the one the index row keeps, so the two agree."""
    load(tmp_path, GERMAN, filename_pattern="")
    assert named("Statement", "Tax Document").endswith(" Steuerbescheinigungen.pdf")
    # A statements app passes no kind, and the alias adds none.
    assert "Kontoauszüge" not in named("Statement")


def test_the_record_keeps_its_category(tmp_path):
    load(tmp_path, GERMAN)
    record = {"date": DATE, "category": "Statement"}
    storage.build_pdf_filename(DATE, "Monthly Statement", "", record=record)
    assert record == {"date": DATE, "category": "Statement"}


def test_a_preview_uses_only_the_kinds_it_is_given(tmp_path):
    load(tmp_path, {"Statement": "Run Map"})
    record = {"date": DATE, "category": "Statement", "summary": "x"}
    assert naming.preview(PATTERN, record, provider="Testco").startswith("Statement/")
    kinds, _, _ = naming.read_kind_aliases(GERMAN)
    assert naming.preview(PATTERN, record, provider="Testco",
                          kinds=kinds).startswith("Kontoauszüge/")


# -- a map that cannot be used ------------------------------------------------------

REFUSED = [
    ({"Statement": ""}, 1, "its name is empty"),
    ({"Statement": "Konto/auszüge"}, 1, "could not be a folder's name"),
    ({"Statement": "Konto:auszüge"}, 1, "could not be a folder's name"),
    ({"Statement": "COM1"}, 1, "could not be a folder's name"),
    ({"Statement": "CONIN$"}, 1, "one Windows keeps for a device"),
    ({"Statement": "Konto‮auszüge"}, 1, "an invisible character"),
    ({"Statement": "Belege", "Tax Document": "belege"}, 2, "gives a kind the name entry 1"),
    ({"Statement": "A", "STATEMENT": "B"}, 2, "names the same kind as entry 1"),
    ({"Statement": 3}, 1, "its name is not text"),
    ({" ": "Belege"}, 1, "it names no kind"),
]


@pytest.mark.parametrize("kinds,entry,why", REFUSED)
def test_a_map_that_cannot_be_used_stops_the_run_by_the_entrys_place(
        tmp_path, capsys, kinds, entry, why):
    with pytest.raises(SystemExit) as stopped:
        load(tmp_path, kinds)
    said = str(stopped.value) + capsys.readouterr().out
    assert "Entry %d of kind_aliases in config.json cannot be used" % entry in said, said
    assert why in said, said
    assert "stopped before saving or moving anything" in said
    assert naming.kind_aliases() == {}


@pytest.mark.parametrize("raw", [["Statement", "Belege"], "Belege", 3])
def test_a_map_that_is_no_mapping_stops_the_run(tmp_path, raw):
    with pytest.raises(SystemExit) as stopped:
        load(tmp_path, raw)
    assert "kind_aliases in config.json cannot be used, since it is not a mapping" in str(
        stopped.value)


def test_one_kind_written_twice_with_one_name_is_taken(tmp_path, capsys):
    load(tmp_path, {"Statement": "Belege", "statement ": "Belege"})
    assert named("Statement").startswith("Belege/")
    assert capsys.readouterr().out == ""


def test_two_kinds_may_swap_their_names(tmp_path):
    load(tmp_path, {"Statement": "Tax Document", "Tax Document": "Statement"})
    assert named("Statement").startswith("Tax Document/")
    assert named("Tax Document").startswith("Statement/")


@pytest.mark.parametrize("flag", ["--login", "--diagnose"])
def test_sign_in_and_the_support_report_go_on_without_a_refused_map(
        tmp_path, capsys, monkeypatch, flag):
    monkeypatch.setattr(sys, "argv", ["testco_docs.py", flag])
    cfg = load(tmp_path, {"Statement": "Belege", "Tax Document": "Belege"})
    said = capsys.readouterr().out
    assert "Entry 2 of kind_aliases in config.json cannot be used" in said
    assert "not taken for this run" in said
    assert cfg["kind_aliases"] == {} and naming.kind_aliases() == {}


def test_a_name_off_one_line_stops_the_run_by_its_place(tmp_path):
    with pytest.raises(SystemExit) as stopped:
        load(tmp_path, {"Statement": "Belege", "Tax Document": "Steuer\nBelege"})
    assert "Entry 2 of kind_aliases in config.json holds a line break" in str(stopped.value)


# -- what travels ---------------------------------------------------------------------

def _tool(name: str):
    path = Path(__file__).resolve().parents[2] / "tools" / ("%s.py" % name)
    spec = importlib.util.spec_from_file_location("tool_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _install(tmp_path):
    install = tmp_path / "Testco Statements"
    install.mkdir()
    (install / "config.example.json").write_text(json.dumps({"owner": ""}), encoding="utf-8")
    return install


def test_the_kind_names_travel_with_the_naming_pattern(tmp_path):
    migrate = _tool("migrate")
    install = _install(tmp_path)
    assert "kind_aliases" in migrate.settings_allowed(install)
    cfg = {"kind_aliases": GERMAN, "filename_pattern": PATTERN,
           "output_dir": str(tmp_path / "out")}
    exported = migrate.settings_of(install, cfg)
    assert exported["kind_aliases"] == GERMAN
    assert migrate.settings_to_apply(install, {}, exported, check_pattern=naming.check) == {
        "kind_aliases": GERMAN, "filename_pattern": PATTERN}


@pytest.mark.parametrize("kinds", [{"Statement": "Belege", "Tax Document": "belege"},
                                   {"Statement": "Be/lege"}, {}])
def test_an_import_takes_no_kind_map_a_run_would_refuse(tmp_path, kinds):
    migrate = _tool("migrate")
    install = _install(tmp_path)
    left_out = []
    assert migrate.settings_to_apply(install, {}, {"kind_aliases": kinds},
                                     left_out=left_out) == {}
    assert left_out == (["kind_aliases"] if kinds else [])


# -- what review of #300 found -----------------------------------------------------

SECRET = "Family reimbursement 4821"


def test_an_alias_never_reaches_a_failure_file_or_a_shaped_name(tmp_path):
    """A name of the person's own is part of every file name a run prints,
    so it is kept out of what is shared as the owner's name is."""
    from paperpull_core import redact, words
    load(tmp_path, {"Receipt": SECRET}, filename_pattern=naming.DEFAULT_RECEIPTS)
    name = storage.build_pdf_filename(DATE, "Coffee", "Receipt", record={"date": DATE})
    assert SECRET in str(name)
    for text in (str(name), "saved " + str(name), SECRET.upper()):
        shaped = words.shape_name(text)
        assert "amily" not in shaped.lower().replace("aaaaaa", "")
        for part in ("Family", "reimbursement", "4821"):
            assert part.lower() not in shaped.lower(), shaped
    assert "reimbursement" not in redact.redact("file " + str(name)).lower()
    assert redact.redact("a FAMILY   Reimbursement 4821 b") == "a [name] b"
    assert redact.redact(SECRET) == "[name]"


def test_an_alias_does_not_reach_a_failure_file(tmp_path):
    from paperpull_core.failure import write_failure
    load(tmp_path, {"Receipt": SECRET}, filename_pattern=naming.DEFAULT_RECEIPTS)
    name = str(storage.build_pdf_filename(DATE, "Coffee", "Receipt", record={"date": DATE}))
    path = write_failure(tmp_path / "diag", "run", "save a file", reason="x",
                         extra={"file": name}, provider="Testco")
    assert path
    text = Path(path).read_text(encoding="utf-8")
    for part in ("Family", "reimbursement", "4821"):
        assert part.lower() not in text.lower(), part


def test_the_alias_is_forgotten_with_the_map(tmp_path):
    from paperpull_core import redact
    load(tmp_path, {"Receipt": SECRET}, filename_pattern=naming.DEFAULT_RECEIPTS)
    assert redact.private_phrases() == (SECRET,)
    naming.set_kind_aliases({})
    assert redact.private_phrases() == ()


@pytest.mark.parametrize("alias", ["Beleg (1 of 2)", "Beleg (2 OF 3) x", "(1 of 1)"])
def test_an_alias_holding_a_part_marker_is_refused(alias):
    kinds, entry, why = naming.read_kind_aliases({"Receipt": alias})
    assert kinds == {} and entry == 1 and "part marker" in why, why


def test_a_refused_marker_is_the_one_rename_reads_and_a_plain_alias_survives_it(tmp_path):
    from paperpull_core import renaming
    load(tmp_path, {"Receipt": "Beleg (nr 2)"}, filename_pattern=naming.DEFAULT_RECEIPTS)
    name = str(storage.build_pdf_filename(DATE, "Coffee", "Receipt", record={"date": DATE}))
    assert name.endswith("Beleg (nr 2).pdf")
    assert renaming._part_of({"PDF Filename": name}) is None
    assert renaming._PART is naming.PART_MARKER
    misread = "%s Coffee Beleg (1 of 2).pdf" % DATE
    assert renaming._part_of({"PDF Filename": misread}) == (1, 2)


@pytest.mark.parametrize("alias", ["Receipt-Invoice", "Receipt_Invoice", "Receipt.Invoice",
                                   "Receipt/Invoice"])
def test_an_alias_joined_by_a_mark_is_kept_out_word_by_word(tmp_path, alias):
    import json as _json
    from paperpull_core import redact, words
    naming.set_kind_aliases({"receipt": alias})
    for text in (alias, "x %s.pdf" % alias):
        assert "invoice" not in words.shape_name(text).lower(), text
        assert "receipt" not in words.shape_name(text).lower(), text
    assert "invoice" not in redact.redact("a %s b" % alias).lower()
    out = tmp_path / "rec.json"
    words.write_shaped(out, {"saved": alias})
    assert "invoice" not in out.read_text(encoding="utf-8").lower()
    assert "receipt" not in out.read_text(encoding="utf-8").lower()


def test_an_account_alias_may_hold_what_reads_as_a_part_marker():
    aliases, entry, why = naming.read_account_aliases({"checking": "Reserve (1 of 2)"})
    assert why == "" and aliases, (entry, why)


def test_an_alias_glued_to_other_letters_is_shaped_whole(tmp_path):
    from paperpull_core import words
    naming.set_kind_aliases({"receipt": "receiptinvoice"})
    for text in ("2026 receiptinvoice 12.pdf", "x RECEIPTINVOICEz y.pdf"):
        assert "receipt" not in words.shape_name(text).lower(), text
        assert "invoice" not in words.shape_name(text).lower(), text
    tree = words.shape_tree({"file": "2026 receiptinvoice 12.pdf"})
    assert "receipt" not in json.dumps(tree).lower() and "invoice" not in json.dumps(tree).lower()
    assert "receipt" in words.shape("a receipt b")


@pytest.mark.parametrize("alias", ["Steps", "requests", "dropped"])
def test_an_alias_that_is_a_report_key_leaves_the_keys_alone(alias):
    from paperpull_core import words
    naming.set_kind_aliases({"receipt": alias})
    out = words.shape_tree({"steps": [{"note": alias}], "requests": 3, "dropped": 1},
                           full_list=True)
    assert set(out) == {"steps", "requests", "dropped"}, out
    assert alias.lower() not in json.dumps(out["steps"]).lower()
