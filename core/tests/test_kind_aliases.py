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


# -- set once for every provider --------------------------------------------------------

def test_the_shared_names_name_a_kind_when_the_config_has_none_of_its_own(tmp_path, capsys):
    cfg = load(tmp_path, shared_kind_aliases=GERMAN)
    assert named("Statement").startswith("Kontoauszüge/")
    assert cfg["shared_kind_aliases"] == GERMAN and "kind_aliases" not in cfg
    assert capsys.readouterr().out == ""


def test_a_providers_own_names_win_over_the_shared_ones_whole(tmp_path):
    """Never mixed, so the kind the own map leaves out keeps its usual name,
    and no kind of one map can end up with the name of a kind of the other."""
    load(tmp_path, {"Statement": "Steuerbescheinigungen"}, shared_kind_aliases=GERMAN)
    assert named("Statement").startswith("Steuerbescheinigungen/")
    assert named("Tax Document").startswith("Tax Document/")


@pytest.mark.parametrize("own", [{}, None])
def test_an_empty_map_of_its_own_is_none(tmp_path, own):
    load(tmp_path, shared_kind_aliases=GERMAN, kind_aliases=own)
    assert named("Statement").startswith("Kontoauszüge/")


@pytest.mark.parametrize("kinds,entry,why", REFUSED)
def test_shared_names_that_cannot_be_used_stop_the_run_by_their_setting(
        tmp_path, kinds, entry, why):
    with pytest.raises(SystemExit) as stopped:
        load(tmp_path, shared_kind_aliases=kinds)
    said = str(stopped.value)
    assert ("Entry %d of shared_kind_aliases in config.json" % entry) in said, said
    assert naming.kind_aliases() == {}


def test_a_refused_own_map_stops_the_run_and_never_takes_the_shared_names(tmp_path):
    with pytest.raises(SystemExit) as stopped:
        load(tmp_path, {"Statement": "Be/lege"}, shared_kind_aliases=GERMAN)
    assert "Entry 1 of kind_aliases in config.json" in str(stopped.value)
    assert naming.kind_aliases() == {}


def test_a_shared_name_off_one_line_stops_the_run_by_its_place(tmp_path):
    with pytest.raises(SystemExit) as stopped:
        load(tmp_path, shared_kind_aliases={"Statement": "Kon\nto"})
    assert "Entry 1 of shared_kind_aliases in config.json holds a line break" in str(stopped.value)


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


def test_the_shared_kind_names_travel_and_one_a_run_would_refuse_does_not(tmp_path):
    migrate = _tool("migrate")
    install = _install(tmp_path)
    exported = migrate.settings_of(install, {"shared_kind_aliases": GERMAN})
    assert migrate.settings_to_apply(install, {}, exported) == {"shared_kind_aliases": GERMAN}
    left_out = []
    assert migrate.settings_to_apply(
        install, {}, {"shared_kind_aliases": {"Statement": "Be/lege"}}, left_out=left_out) == {}
    assert left_out == ["shared_kind_aliases"]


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
    """The uncommon words of a name of the person's own are kept out of what
    is shared as the owner's name is, and a common one, Family, is not."""
    from paperpull_core import redact, words
    load(tmp_path, {"Receipt": SECRET}, filename_pattern=naming.DEFAULT_RECEIPTS)
    name = storage.build_pdf_filename(DATE, "Coffee", "Receipt", record={"date": DATE})
    assert SECRET in str(name)
    for text in (str(name), "saved " + str(name), SECRET.upper()):
        shaped = words.shape_name(text)
        for part in ("reimbursement", "4821"):
            assert part in text.lower() or part in text
            assert part not in shaped.lower(), shaped
    assert "reimbursement" not in redact.redact("file " + str(name)).lower()
    assert redact.redact("a REIMBURSEMENT b") == "a [name] b"


def test_an_alias_does_not_reach_a_failure_file(tmp_path):
    """A plain-words value is one _only_safe keeps, so only the alias's
    registration keeps its word out of the file."""
    from paperpull_core.failure import write_failure
    load(tmp_path, {"Receipt": "Family reimbsxyzzy"}, filename_pattern=naming.DEFAULT_RECEIPTS)
    path = write_failure(tmp_path / "diag", "run", "save a file", reason="x",
                         extra={"saved": "saved reimbsxyzzy"}, provider="Testco")
    text = Path(path).read_text(encoding="utf-8")
    assert "saved" in text.lower()
    assert "reimbsxyzzy" not in text.lower()


def test_the_alias_is_forgotten_with_the_map(tmp_path):
    from paperpull_core import redact
    load(tmp_path, {"Receipt": SECRET}, filename_pattern=naming.DEFAULT_RECEIPTS)
    assert "reimbursement" in redact.alias_words()
    assert "Family" not in redact.alias_words()
    naming.set_kind_aliases({})
    assert redact.alias_words() == []


def test_a_name_in_an_alias_is_shaped_everywhere_and_a_common_word_stays():
    from paperpull_core import redact, words
    naming.set_kind_aliases({"receipt": "Müller Familie"})
    assert "Müller" in redact.alias_words() and "Familie" in redact.alias_words()
    assert words.shape("the Müller and") == "the aaaaaa and"
    assert words.shape("the Family and") == "the Family and"
    naming.set_kind_aliases({"receipt": "Reimb4821"})
    import json as _json
    assert words.shape_name("x Reimb4821 y.pdf") == "a aaaaa9999 a.pdf"
    assert "reimb" not in _json.dumps(words.shape_tree({"f": "Reimb4821.pdf"})).lower()
    assert redact.redact("see reimb4821") == "see [name]"


def test_the_words_of_an_alias_are_split_on_every_mark():
    from paperpull_core import redact
    naming.set_kind_aliases({"receipt": "Bryanfamily-Reimb_Xyzzy.Plugh/Receipt"})
    assert redact.alias_words() == ["Bryanfamily", "Reimb", "Xyzzy", "Plugh"]


def test_a_hyphenated_alias_of_common_words_is_left_as_it_is():
    from paperpull_core import words
    naming.set_kind_aliases({"receipt": "Receipt-Invoice"})
    assert words.shape("the Receipt-Invoice and") == "the Receipt-Invoice and"


@pytest.mark.parametrize("alias", ["recording", "Steps", "paperpull", "kind", "requests"])
def test_an_alias_never_changes_a_key_or_value_a_recording_needs(alias, tmp_path):
    """Run through a full recording, written and read back by
    tools/read_recording.py, as a report of ours is."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
    import read_recording
    from paperpull_core import words
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from test_a_recording_keeps_no_word_off_the_list import click, recording
    naming.set_kind_aliases({"receipt": alias})
    rec, page = recording()
    click(page, "Download")
    report = rec.stop()
    out = tmp_path / "recording.json"
    words.write_shaped(out, report, full_list=True)
    back = read_recording.load(out)
    assert back["kind"] == "paperpull-recording"
    assert set(back) == set(report)
    assert read_recording.steps_of(back)
    assert set(back["steps"][0]) == set(report["steps"][0])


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


def test_an_account_alias_may_hold_what_reads_as_a_part_marker():
    aliases, entry, why = naming.read_account_aliases({"checking": "Reserve (1 of 2)"})
    assert why == "" and aliases, (entry, why)




def test_an_alias_word_among_the_apps_own_words_is_not_hidden():
    from paperpull_core import words
    naming.set_kind_aliases({"receipt": "Kroger Beleg"})
    own = words.words_for("Kroger")
    assert words.shape("a kroger.com page", own) == "a kroger.com page"
    assert words.shape("a Beleg page", own) == "a aaaaa page"
    assert words.shape("a kroger.com page") != "a kroger.com page"


def test_a_merge_through_private_words_never_copies_an_alias_word_over(tmp_path):
    from paperpull_core import redact
    redact.set_private_words(["June Price"])
    naming.set_kind_aliases({"receipt": "Reimbsxyzzy"})
    redact.set_private_words(redact.private_words() + ["Merged"])
    assert redact.private_words() == ["June", "Price", "Merged"]
    assert redact.alias_words() == ["Reimbsxyzzy"]
    naming.set_kind_aliases({"receipt": "Other"})
    redact.set_private_words(redact.private_words() + ["More"])
    assert "Reimbsxyzzy" not in redact.private_words() + redact.alias_words()
    naming.set_kind_aliases({})
    assert redact.alias_words() == []
    redact.set_private_words([])


def test_a_refused_map_leaves_no_alias_word_behind(tmp_path):
    from paperpull_core import redact
    load(tmp_path, {"Receipt": "Reimbsxyzzy"})
    assert redact.alias_words() == ["Reimbsxyzzy"]
    with pytest.raises(SystemExit):
        load(tmp_path, {"Receipt": "Reimbsxyzzy", "Invoice": "reimbsxyzzy"})
    assert redact.alias_words() == []


@pytest.mark.parametrize("alias", ["1 of 2", "12 OF 30"])
def test_an_alias_that_is_itself_a_part_is_refused(alias):
    kinds, entry, why = naming.read_kind_aliases({"Receipt": alias})
    assert kinds == {} and entry == 1 and "part" in why, why
    assert naming.read_account_aliases({"checking": alias})[2] == ""
