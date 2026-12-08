"""account_aliases, the name {account} renders for each account (#281).

    "filename_pattern": "{account}/{year}/{date} {summary}",
    "account_aliases": {
        "Blue Card (...1111)": "Blue Card 1111",
        "Red Card": "Red Card 3333"
    }

The map is read at load_config and applied in naming.fields_of, so a
download and Rename name a file alike, while the record keeps the account
as the site lists it. A map that cannot be used whole stops a run that may
save or move a document, each entry said by its place and never by an
account's name or its alias. listing.read_whole() says by count when an
entry names no listed account. The map stays on its computer and with its
person. Every app's own download and Rename under an alias is held by the
census test_every_app_files_under_an_account_alias.py.

Every folder here is a throwaway one under tmp_path, and every name is
made up.
"""
import json
import sys
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from paperpull_core import naming, storage  # noqa: E402
from paperpull_core.storage import Paths  # noqa: E402

DATE = "2026-09-12"
PATTERN = "[{account}/]{date:yyyy-mm-dd} {provider} {summary}"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["testco_docs.py"])
    storage.set_filename_patterns({})
    getattr(naming, "set_account_aliases", lambda _aliases: None)({})
    yield
    storage.set_filename_patterns({})
    getattr(naming, "set_account_aliases", lambda _aliases: None)({})


def load(tmp_path, aliases=None, **settings):
    cfg = {"output_dir": str(tmp_path / "out"), "filename_pattern": PATTERN}
    if aliases is not None:
        cfg["account_aliases"] = aliases
    cfg.update(settings)
    folder = tmp_path / "app"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "config.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    return storage.load_config(path)


def named(account) -> str:
    name = storage.build_pdf_filename(DATE, "Monthly Statement", "",
                                      record={"date": DATE, "account": account})
    return "%s/%s" % (name.folder, name) if name.folder else str(name)


# -- what {account} renders -----------------------------------------------------------

def test_an_alias_names_the_accounts_folder_and_file(tmp_path):
    load(tmp_path, {"Blue Card (...1111)": "Blue Card 1111"})
    assert named("Blue Card (...1111)") == \
        "Blue Card 1111/2026-09-12 Testco Monthly Statement.pdf"


def test_an_account_the_map_leaves_out_keeps_the_name_the_site_gives_it(tmp_path):
    load(tmp_path, {"Blue Card (...1111)": "Blue Card 1111"})
    assert named("Red Card") == "Red Card/2026-09-12 Testco Monthly Statement.pdf"


def test_a_name_is_compared_as_the_account_map_compares_it(tmp_path):
    """Spaces around it and a decomposed accent are one name (storage.account_name)."""
    decomposed = unicodedata.normalize("NFD", "  Épargne 2222 ")
    load(tmp_path, {decomposed: " Savings 2222 "})
    assert named("Épargne 2222") == "Savings 2222/2026-09-12 Testco Monthly Statement.pdf"


def test_with_no_map_every_name_is_what_it_was(tmp_path):
    load(tmp_path, {"Blue Card (...1111)": "Blue Card 1111"})
    load(tmp_path)
    assert named("Blue Card (...1111)").startswith("Blue Card (...1111)/")


def test_the_default_pattern_names_no_account_so_an_alias_changes_nothing(tmp_path):
    load(tmp_path, {"Checking 1111": "Everyday"}, filename_pattern="")
    assert named("Checking 1111") == "2026-09-12 Testco Monthly Statement.pdf"


def test_the_record_keeps_the_account_the_site_gives_it(tmp_path):
    load(tmp_path, {"Checking 1111": "Everyday"})
    record = {"date": DATE, "account": "Checking 1111"}
    storage.build_pdf_filename(DATE, "Monthly Statement", "", record=record)
    assert record == {"date": DATE, "account": "Checking 1111"}


def test_a_new_binding_takes_the_last_configs_aliases_away(tmp_path):
    load(tmp_path, {"Checking 1111": "Everyday"})
    storage.bind(storage.spec())
    assert naming.account_aliases() == {}


def test_a_preview_uses_only_the_aliases_it_is_given(tmp_path):
    load(tmp_path, {"Checking 1111": "Everyday"})
    record = {"date": DATE, "account": "Checking 1111", "summary": "Statement"}
    assert naming.preview(PATTERN, record, provider="Testco").startswith("Checking 1111/")
    assert naming.preview(PATTERN, record, provider="Testco",
                          aliases={"Checking 1111": "Daily"}).startswith("Daily/")


# -- what a map may hold ------------------------------------------------------------------

NAMES = ("Blue Card", "1111", "Green", "2222", "Red", "Card A", "card a", "Savings")

REFUSED = [
    ({"Blue Card 1111": ""}, 1, "its name is empty"),
    ({"Blue Card 1111": "Card A", "Green 2222": "   "}, 2, "its name is empty"),
    ({"Blue Card 1111": 7}, 1, "its name is not text"),
    ({"  ": "Card A"}, 1, "it names no account"),
    ({"Blue Card 1111": "Card A/1111"}, 1, "could not be a folder's name"),
    ({"Blue Card 1111": "Card A\\1111"}, 1, "could not be a folder's name"),
    ({"Blue Card 1111": "Card: A"}, 1, "could not be a folder's name"),
    ({"Blue Card 1111": "Card A?"}, 1, "could not be a folder's name"),
    ({"Blue Card 1111": ".Card A"}, 1, "could not be a folder's name"),
    ({"Blue Card 1111": "Card A."}, 1, "could not be a folder's name"),
    ({"Blue Card 1111": "CON"}, 1, "could not be a folder's name"),
    ({"Blue Card 1111": "..."}, 1, "could not be a folder's name"),
    ({"Blue Card 1111": "Card A" * 20}, 1, "could not be a folder's name"),
    ({"Blue Card 1111": "Card A", "Green 2222": "Card A"}, 2, "entry 1 gives another account"),
    ({"Blue Card 1111": "Card A", "Red": "Savings", "Green 2222": "card a"}, 3,
     "entry 1 gives another account"),
    ({"Épargne": "Card A", unicodedata.normalize("NFD", "Épargne"): "Savings"}, 2,
     "the same account as entry 1"),
]


@pytest.mark.parametrize("aliases,entry,why", REFUSED)
def test_a_map_that_cannot_be_used_stops_the_run_and_names_only_the_entrys_place(
        tmp_path, capsys, aliases, entry, why):
    with pytest.raises(SystemExit) as stopped:
        load(tmp_path, aliases)
    said = str(stopped.value) + capsys.readouterr().out
    assert "Entry %d of account_aliases in config.json cannot be used" % entry in said, said
    assert why in said, said
    assert "stopped before saving or moving anything" in said
    for name in NAMES + ("Épargne", "Card A" * 2):
        assert name not in said, (name, said)
    assert naming.account_aliases() == {}


@pytest.mark.parametrize("aliases", [
    {"Blue Card 1111": "Card A\n1111"},
    {"Blue Card\n1111": "Card A"},
    {"Green 2222": "Savings", "Blue Card 1111": "Card A "},
])
def test_a_name_off_one_line_stops_the_run_by_its_place(tmp_path, capsys, aliases):
    with pytest.raises(SystemExit) as stopped:
        load(tmp_path, aliases)
    said = str(stopped.value) + capsys.readouterr().out
    entry = len(aliases)
    assert "Entry %d of account_aliases in config.json holds a line break" % entry in said, said
    for name in NAMES:
        assert name not in said, (name, said)


@pytest.mark.parametrize("raw", [["Blue Card 1111", "Card A"], "Card A", 3])
def test_a_map_that_is_no_mapping_stops_the_run(tmp_path, raw):
    with pytest.raises(SystemExit) as stopped:
        load(tmp_path, raw)
    said = str(stopped.value)
    assert "account_aliases in config.json cannot be used, since it is not a mapping" in said
    assert "Card A" not in said and "Blue" not in said


def test_one_account_written_twice_with_one_alias_is_taken(tmp_path, capsys):
    load(tmp_path, {"Épargne": "Savings", unicodedata.normalize("NFD", "Épargne "): "savings"})
    assert named("Épargne").startswith("Savings/")
    assert capsys.readouterr().out == ""


def test_an_alias_may_be_another_entrys_account(tmp_path):
    """Two accounts swap names, and no two of them share one."""
    load(tmp_path, {"Card A": "Card B", "Card B": "Card A"})
    assert named("Card A").startswith("Card B/")
    assert named("Card B").startswith("Card A/")


@pytest.mark.parametrize("flag", ["--login", "--diagnose"])
def test_sign_in_and_the_support_report_go_on_without_a_refused_map(
        tmp_path, capsys, monkeypatch, flag):
    monkeypatch.setattr(sys, "argv", ["testco_docs.py", flag])
    cfg = load(tmp_path, {"Blue Card 1111": "Card A", "Green 2222": "Card A"})
    said = capsys.readouterr().out
    assert "Entry 2 of account_aliases in config.json cannot be used" in said
    assert "not taken for this run" in said
    assert "Card A" not in said and "Blue" not in said
    assert cfg["account_aliases"] == {} and naming.account_aliases() == {}


# -- the notice that an entry matched no account ------------------------------------

class _Listed:
    """Enough of an app for listing.read_whole, its folders the core's own
    Paths and its discovery a real file."""

    def __init__(self, tmp_path, accounts):
        self.paths = Paths(tmp_path / "out")
        self.paths.ensure()
        self.discovery = storage.JsonStore(self.paths.discovery_json)
        self.discovery.load()
        for n, account in enumerate(accounts):
            self.discovery.update("k%d" % n, {"account": account, "date": DATE}, save=False)
        self.args = None


def test_a_listing_says_by_count_when_an_alias_names_no_listed_account(tmp_path, capsys):
    from paperpull_core import listing
    load(tmp_path, {"Card 1234": "Everyday", "Old Loan 9999": "Loan"})
    capsys.readouterr()
    listing.read_whole(_Listed(tmp_path, ["Card 1234", "Checking 5678"]))
    said = " ".join(capsys.readouterr().out.split())
    assert "1 of the 2 names in account_aliases are for no account Testco has listed" in said, said
    assert "renamed" in said
    for name in ("Old Loan", "9999", "Loan", "Everyday", "Card 1234"):
        assert name not in said, (name, said)


def test_a_map_of_one_entry_says_so_in_the_singular(tmp_path, capsys):
    from paperpull_core import listing
    load(tmp_path, {"Old Loan 9999": "Loan"})
    capsys.readouterr()
    listing.read_whole(_Listed(tmp_path, ["Card 1234"]))
    said = " ".join(capsys.readouterr().out.split())
    assert "The name in account_aliases is for no account Testco has listed" in said, said


@pytest.mark.parametrize("aliases", [None, {"Card 1234": "Everyday"},
                                     {" Card 1234 ": "Everyday"}])
def test_a_listing_says_nothing_when_every_alias_matched_or_there_is_no_map(
        tmp_path, capsys, aliases):
    from paperpull_core import listing
    load(tmp_path, aliases)
    capsys.readouterr()
    listing.read_whole(_Listed(tmp_path, ["Card 1234", "Checking 5678"]))
    assert "account_aliases" not in capsys.readouterr().out


# -- what travels and what a second person gets -------------------------------------

def _tool(name: str):
    import importlib.util
    path = Path(__file__).resolve().parents[2] / "tools" / ("%s.py" % name)
    spec = importlib.util.spec_from_file_location("tool_" + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_aliases_never_travel_to_another_computer(tmp_path):
    migrate = _tool("migrate")
    install = tmp_path / "Testco Statements"
    install.mkdir()
    # Even listed in an example config, as a setting somebody chose would be.
    (install / "config.example.json").write_text(
        json.dumps({"account_aliases": {}, "owner": ""}), encoding="utf-8")
    assert "account_aliases" in migrate.MACHINE_KEYS
    assert "account_aliases" not in migrate.settings_allowed(install)
    assert migrate.settings_to_apply(
        install, {}, {"account_aliases": {"Card 1234": "Everyday"}}) == {}


def test_a_second_person_starts_with_no_aliases(tmp_path):
    add_account = _tool("add_account")
    install = tmp_path / "Testco Statements"
    install.mkdir()
    (install / "config.json").write_text(json.dumps({
        "output_dir": ".", "owner": "First",
        "account_aliases": {"Card 1234": "Everyday"}}), encoding="utf-8")
    made = add_account.make_config(install, "spouse")
    assert "account_aliases" not in json.loads(made.read_text(encoding="utf-8"))
