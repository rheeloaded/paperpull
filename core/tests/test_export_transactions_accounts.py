"""tools/export_transactions.py, a file of some of a provider's accounts
(#404). A choice of accounts never makes a file that leaves something out
without saying so, and with none chosen the export is what it was. Every
account, statement and amount here is made up."""
import csv
import importlib.util
import json
import re
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools" / "export_transactions.py"
spec = importlib.util.spec_from_file_location("export_transactions_accounts", TOOL)
xt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(xt)

COLUMNS = ["Account Holder", "Document Date", "Document Summary", "Document Title", "PDF Full Path"]
PARENT, CHILD, JOINT = "Everyday (...1111)", "Young Saver (...2222)", "Household (...3333)"


def _bank(root, docs, folder="A Bank Statements", provider="A Bank", config=None, column=False,
          relative=True):
    """An install holding `docs`, each (file name, account or None, extras
    for its record), with its index and its progress.json."""
    home = root / folder
    (home / "Statements").mkdir(parents=True)
    rows, records = [], {}
    for n, (name, account, extra) in enumerate(docs):
        rel = Path("Statements") / name
        (home / rel).write_bytes(b"%PDF " + name.encode())
        where = str(rel if relative else home / rel)
        date = "2026-%02d-15" % (n + 1)
        rows.append({"Account Holder": "", "Document Date": date, "Document Summary": "Statement",
                     "Document Title": "Statement", "PDF Full Path": where, "Account": account or ""})
        if account is not None:
            records["key-%d" % n] = {"date": date, "title": "Statement", "account": account,
                                     "pdf_path": where, "downloaded_ok": True, **extra}
    with open(home / (provider + " Document Index.csv"), "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS + (["Account"] if column else []), extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    if not column:
        (home / "progress.json").write_text(json.dumps(records), encoding="utf-8")
    (home / "config.json").write_text(json.dumps({"output_dir": ".", **(config or {})}), encoding="utf-8")
    return home


@pytest.fixture(autouse=True)
def read(monkeypatch, tmp_path):
    """Each PDF read as one purchase named for its file."""
    pytest.importorskip("pdfplumber")
    pytest.importorskip("openpyxl")
    monkeypatch.setattr(xt, "pdf_lines", lambda p: ["01/03/2026 SHOP %s $10.00" % p.stem.upper()])
    monkeypatch.delenv("PAPERPULL_RUN_MARK", raising=False)
    # The tool runs from a folder that is not the install's.
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    root = tmp_path / "installs"
    root.mkdir()
    return root


FAMILY = [("a.pdf", PARENT, {}), ("b.pdf", CHILD, {}), ("c.pdf", CHILD, {})]


def _export(root, accounts=None, provider="A Bank", as_csv=True, **how):
    return xt.export(root, None, provider, as_csv, log=lambda *_: None, accounts=accounts, **how)


def _rows(r):
    with open(r["path"], encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _shops(r):
    return sorted(row["Description"] for row in _rows(r))


def _labels(root, provider="A Bank"):
    return [a["account"] for a in xt.provider_accounts(root, provider)]


def test_with_none_chosen_every_account_is_taken_as_before(read):
    _bank(read, FAMILY)
    for provider, name in (("A Bank", "A Bank Transactions.csv"), (None, "All Transactions.csv")):
        for accounts in (None, []):
            r = _export(read, accounts, provider)
            assert Path(r["path"]).name == name
            assert _shops(r) == ["SHOP A", "SHOP B", "SHOP C"]
            assert list(_rows(r)[0]) == xt.TXN_COLUMNS and r["holds"] == []


@pytest.mark.parametrize("column", [False, True], ids=["from the records", "from the index"])
@pytest.mark.parametrize("relative", [True, False])
def test_one_account_or_more_are_taken_alone(read, column, relative):
    _bank(read, FAMILY + [("d.pdf", JOINT, {})], column=column, relative=relative)
    assert _labels(read) == [PARENT, JOINT, CHILD]
    one = _export(read, [CHILD])
    assert _shops(one) == ["SHOP B", "SHOP C"]
    assert {row["Account Name"] for row in _rows(one)} == {CHILD}
    assert _shops(_export(read, [CHILD, PARENT])) == ["SHOP A", "SHOP B", "SHOP C"]


def test_a_file_of_some_accounts_says_which_and_never_replaces_the_full_one(read):
    _bank(read, FAMILY)
    full = Path(_export(read)["path"])
    before = full.read_bytes()
    r = _export(read, [CHILD])
    assert Path(r["path"]).name == "A Bank - Young Saver (...2222) Transactions.csv"
    assert full.read_bytes() == before
    assert r["holds"] == ["This file holds 1 of 2 accounts at A Bank.",
                          CHILD + ": 2 transactions from 2 statements.",
                          "Left out: %s." % PARENT]


def test_the_workbook_has_a_sheet_of_what_is_in_it(read):
    import openpyxl
    _bank(read, FAMILY)
    wb = openpyxl.load_workbook(_export(read, [CHILD], as_csv=False)["path"])
    assert wb.sheetnames == ["Transactions", "Statements", "Accounts"]
    assert [[c.value for c in line] for line in wb["Accounts"].iter_rows(min_row=2)] == [
        ["A Bank", PARENT, "no", 0, 1], ["A Bank", CHILD, "yes", 2, 2]]
    assert [c.value for c in wb["Statements"][1]][:3] == ["Provider", "Account", "Account Name"]
    full = openpyxl.load_workbook(_export(read, as_csv=False)["path"])
    assert full.sheetnames == ["Transactions", "Statements"]
    assert [c.value for c in full["Transactions"][1]] == xt.TXN_COLUMNS


def test_an_account_goes_by_its_alias_and_answers_to_its_site_name(read):
    _bank(read, FAMILY, config={"account_aliases": {CHILD: "Kid"}})
    assert _labels(read) == [PARENT, "Kid"]
    for name in ("Kid", "kid", CHILD):
        r = _export(read, [name])
        assert _shops(r) == ["SHOP B", "SHOP C"] and "- Kid Transactions" in r["path"]


def test_an_alias_map_a_run_refuses_is_not_used(read):
    _bank(read, FAMILY, config={"account_aliases": {CHILD: "a/b"}})
    assert _labels(read) == [PARENT, CHILD]


def test_an_alias_that_is_another_accounts_name_is_told_apart(read):
    _bank(read, FAMILY, config={"account_aliases": {CHILD: PARENT}})
    labels = _labels(read)
    assert sorted(labels) == sorted([PARENT, "%s (%s)" % (PARENT, CHILD)])
    assert _shops(_export(read, ["%s (%s)" % (PARENT, CHILD)])) == ["SHOP B", "SHOP C"]
    assert _shops(_export(read, [PARENT])) == ["SHOP A"]


def test_two_peoples_accounts_of_one_name_are_two(read):
    """A second person's records are in a folder of their own, and the
    config naming their aliases is beside the first person's."""
    home = _bank(read, [("a.pdf", "Checking", {})])
    _bank(read, [("b.pdf", "Checking", {}), ("c.pdf", CHILD, {})], folder="A Bank Statements - Sam")
    (home / "config.sam.json").write_text(json.dumps({
        "output_dir": "../A Bank Statements - Sam", "account_aliases": {CHILD: "Kid"}}), encoding="utf-8")
    # The config in Sam's own folder names no folder of records.
    (read / "A Bank Statements - Sam" / "config.json").unlink()
    assert _labels(read) == ["Checking, A Bank Statements", "Checking, A Bank Statements - Sam",
                             "Kid, A Bank Statements - Sam"]
    assert _shops(_export(read, ["Checking, A Bank Statements - Sam"])) == ["SHOP B"]
    with pytest.raises(RuntimeError, match="more than one account"):
        _export(read, ["Checking"])


@pytest.mark.parametrize("name", ["Nobody", "", "Young"])
def test_a_name_that_is_no_account_is_refused_and_nothing_is_written(read, name):
    """Beside a name that is one, too, or the file would lack an account
    that was asked for."""
    _bank(read, FAMILY)
    with pytest.raises(RuntimeError) as refused:
        _export(read, [PARENT, name])
    assert "Nothing was written." in str(refused.value) and CHILD in str(refused.value)
    assert not list(read.glob("*Transactions*"))


def test_a_statement_with_no_account_recorded_is_never_left_out_unsaid(read):
    _bank(read, FAMILY + [("d.pdf", None, {}), ("e.pdf", "", {})])
    assert xt.provider_accounts(read, "a bank")[-1] == {
        "account": xt.NOT_RECORDED, "pdfs": 2, "recorded": False}
    r = _export(read, [PARENT])
    assert r["holds"][0] == "This file holds 1 of 2 accounts at A Bank."
    assert r["holds"][-1].startswith("Also left out: 2 statements with no account recorded")
    assert _shops(_export(read, [xt.NOT_RECORDED])) == ["SHOP D", "SHOP E"]


def test_records_that_cannot_be_read_name_no_account(read):
    home = _bank(read, FAMILY)
    (home / "progress.json").write_text("{not json", encoding="utf-8")
    assert _labels(read) == [xt.NOT_RECORDED]


def test_a_combined_statement_comes_with_either_account_and_says_so(read):
    """One a bank lists under two accounts is one record, filed under the
    first and naming the other in shared_with."""
    _bank(read, [("a.pdf", PARENT, {}), ("b.pdf", PARENT, {"shared_with": [CHILD]})])
    r = _export(read, [CHILD])
    assert _shops(r) == ["SHOP B"]
    assert _rows(r)[0]["Account Name"] == "%s; %s" % (PARENT, CHILD)
    assert any(s.startswith("1 statement of these also covers " + PARENT) for s in r["holds"])
    assert not any("also cover" in s for s in _export(read, [CHILD, PARENT])["holds"])


def test_an_account_that_gives_nothing_is_said_by_name(read, monkeypatch):
    """An empty file, or one short of a statement, never passes for all of
    the account's transactions."""
    home = _bank(read, FAMILY)

    def lines(p):
        if p.stem == "b":
            raise ValueError("broken")
        return ["Nothing happened"]
    monkeypatch.setattr(xt, "pdf_lines", lines)
    (home / "Statements" / "c.pdf").unlink()
    for _ in range(2):                       # read, and then from the cache
        r = _export(read, [PARENT, CHILD])
        assert _rows(r) == []
        assert r["holds"][1:] == [
            PARENT + ": 0 transactions from 1 statement.",
            CHILD + ": 0 transactions from 1 statement, 1 of which could not be read.",
            "1 statement of these accounts is not on disk, so not in this file."]


def test_an_account_with_no_statement_on_disk_is_not_offered(read):
    home = _bank(read, FAMILY)
    (home / "Statements" / "a.pdf").unlink()
    assert _labels(read) == [CHILD]
    with pytest.raises(RuntimeError, match="not an account with statements on disk"):
        _export(read, [PARENT])


def test_many_accounts_make_a_file_name_that_can_be_saved(read):
    names = ["Account Number %d With A Long Name" % n for n in range(6)]
    _bank(read, [("%d.pdf" % n, name, {}) for n, name in enumerate(names)])
    r = _export(read, names)
    assert re.fullmatch(r"A Bank - %s and 5 more [0-9a-f]{10} Transactions\.csv" % names[0], Path(r["path"]).name)
    assert len({row["Account Name"] for row in _rows(r)}) == 6


def _named_apart(root, *choices):
    """Each choice exported twice has one name both times, no two choices
    have one name, capitals aside, and no file replaced another."""
    names = []
    for chosen in choices:
        first, again = (Path(_export(root, chosen)["path"]) for _ in range(2))
        assert first == again
        assert {row["Account Name"] for row in _rows({"path": first})} == set(chosen)
        names.append(first.name)
    assert len({n.casefold() for n in names}) == len(choices)
    assert len(list(root.glob("*Transactions.csv"))) == len(choices)
    return names


def test_two_choices_with_one_first_account_and_count_have_files_of_their_own(read):
    names = ["%s Account With A Long Name (...%d)" % (kind, n) for kind, n in (
        ("Checking", 1111), ("Savings", 2222), ("Card", 3333), ("Savings", 4444), ("Card", 5555))]
    _bank(read, [("%d.pdf" % n, name, {}) for n, name in enumerate(names)])
    a, b = _named_apart(read, sorted(names[:3]), sorted([names[0], *names[3:]]))
    assert " and 2 more " in a and " and 2 more " in b


def test_two_long_names_alike_in_their_first_80_characters_have_files_of_their_own(read):
    long = "A" * 85
    _bank(read, [("a.pdf", long + " One", {}), ("b.pdf", long + " Two", {})])
    _named_apart(read, [long + " One"], [long + " Two"])
    assert Path(_export(read)["path"]).name == "A Bank Transactions.csv"


@pytest.mark.parametrize("one, other", [
    ("Joint: 1", "Joint 1"), ("Kid", "KID"), ("Joint, Kid", "Joint")],
    ids=["a character no file name holds", "capitals", "a comma"])
def test_two_names_a_file_name_could_not_tell_apart_have_files_of_their_own(read, one, other):
    _bank(read, [("a.pdf", one, {}), ("b.pdf", other, {}), ("c.pdf", "Kid", {})])
    _named_apart(read, [one], [other], *([["Joint", "Kid"]] if "," in one else []))


def test_a_shortened_name_is_the_same_wherever_the_installs_are(read, tmp_path):
    long, names = "A" * 85, []
    for root in (read, tmp_path / "moved"):
        root.mkdir(exist_ok=True)
        _bank(root, [("a.pdf", long, {})])
        names.append(Path(_export(root, [long])["path"]).name)
    assert names[0] == names[1]


def test_the_command_line_lists_the_accounts_and_takes_the_ones_named(read, capsys, monkeypatch):
    _bank(read, FAMILY)
    root = ["--root", str(read)]
    assert xt.main(root + ["--list-accounts"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "A Bank", "  %s (1 PDF)" % PARENT, "  %s (2 PDFs)" % CHILD]
    assert not list(read.glob("*Transactions*"))
    monkeypatch.setenv("PAPERPULL_RUN_MARK", "0" * 32)
    assert xt.main(root + ["--provider", "a bank", "--account", CHILD, "--account", PARENT, "--csv"]) == 0
    said = capsys.readouterr().out.splitlines()
    assert "This file holds 2 of 2 accounts at A Bank." in said
    assert json.loads(said[-1].split(" ", 2)[2])["holds"][1] == PARENT + ": 1 transaction from 1 statement."
    assert xt.main(root + ["--provider", "A Bank", "--account", "Nobody"]) == 2
    assert "Nobody is not an account" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        xt.main(root + ["--account", CHILD])
    assert "--account needs --provider" in capsys.readouterr().err
