"""Every app renames each file for its own record, never for another's.

Rename names a file from the record its app keeps, so a naming pattern can
use what the record knows, an account or an order number (#26, #50). It
found that record by the row's date and title, and merged every record of
one date and title into one. American Family titles every bill's statement
"Account Statement" and its date, and keeps the bill's account part only
in the summary, the key and the account field. With two bills that each
had a statement of one day, Rename offered to give the first bill's file
the second bill's account part and a " (2)", and after a pattern change
both files were named for the second bill. Nothing was lost and the index
kept the right summary, but the file names said the wrong account. Citi
titles every card's statement the same way. The release review of 0.44.0
found it.

A row is now the document whose record names the row's own file, and a
date and a title are asked only where no record names it
(renaming._Known).

Each app here is built as it is at home, from its own code, with a made-up
config and output folder and no browser to reach for. Two documents of one
date and one title for two accounts, told apart the way the app tells them
apart, are written down by the app's own record and index code, each with a
file of its own named the way its download names one. Then the naming
pattern changes and the app's own Rename runs with --apply, as the panel's
File names page has it run. Each file, found by the bytes in it, has to
carry its own account and nothing of the other's, and the index and the
run state have to point at it.

An app that keeps a document under the provider's own id runs a second
time with an id on each document, since that record was keyed here by the
id and its row, which carries no id, by its date and title, so Rename
never found it at all.

A receipt app tells two purchases apart by order number, which its rows
carry, so for those this shows that what worked before still does.

The second of two files that wanted one name is told apart the way its
download told it apart, by what the download hands unique_path, the last
six characters of the id a document's record keeps, the order number for
a purchase and the first day it covers for a PayPal business statement.
Rename asked the index row, which carries an order number and never a
document's id, so under the very pattern the files were saved by, a
preview offered to rename "... Monthly Statement OC2222.pdf" to
"... (2).pdf", the complaint of #43 and #49 back again. A document's file
here is saved where the app's own download_one would save it, taken at
the moment it asks unique_path, so these hold Rename to what each app's
download does, and an id a later listing writes over the one the
download used does not move the file.

Download again takes the second document again and saves it beside its
first copy, "... OC2222 (2).pdf", and its record names the new copy. No
record names the old one and two share its date and title, so whose it is
cannot be told, and the preview offered "... OC2222.pdf" a " (2)". Its
name keeps the ending one document of its date and title would give it.
"""
import ast
import importlib
import inspect
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from paperpull_core import storage as core_storage
from paperpull_core.models import IN_STORE, ONLINE, State

REPO = Path(__file__).resolve().parents[2]

DATE = "2026-09-12"
ACCOUNTS = ("1111", "2222")
# What the File names page might be set to. The account and the order
# number are fields only a record has, so a file carries its own only when
# Rename found its own record.
PATTERN = "{date:yyyy-mm-dd} {provider}[ {account}][ {number}] {summary}"
RENAMED_BOTH = "Renamed 2 file(s)"
NAMED_ALREADY = "Every file is already named the way this app names them."


def entry_of(app: Path):
    for pattern in ("*_docs.py", "*_receipts.py"):
        found = sorted(app.glob(pattern))
        if found:
            return found[0]
    return None


def renames_through_the_core(app: Path) -> bool:
    """An app whose Rename is the core's, found by a call to
    renaming.run_for in its own code and never by its name."""
    tree = ast.parse(entry_of(app).read_text(encoding="utf-8-sig"))
    return any(isinstance(node, ast.Call) and ast.unparse(node.func) == "renaming.run_for"
               for node in ast.walk(tree))


APPS = sorted(d for d in (REPO / "apps").iterdir()
              if d.is_dir() and entry_of(d) and renames_through_the_core(d))
IDS = [d.name for d in APPS]


def is_empty(value) -> bool:
    return isinstance(value, ast.Constant) and not value.value


def key_it_reads(value, fn):
    """The key of a listed document that a document_id= argument reads, from
    d.get("key"), d.get("key") or "", or a name the same method gives one of
    those, and None when it reads something else."""
    if isinstance(value, ast.BoolOp) and isinstance(value.op, ast.Or):
        return key_it_reads(value.values[0], fn)
    if (isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute)
            and value.func.attr == "get" and value.args
            and isinstance(value.args[0], ast.Constant) and isinstance(value.args[0].value, str)):
        return value.args[0].value
    if isinstance(value, ast.Name):
        for node in ast.walk(fn):
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and isinstance(node.targets[0], ast.Name) and node.targets[0].id == value.id):
                found = key_it_reads(node.value, fn)
                if found:
                    return found
    return None


def what_its_site_lists(app: Path) -> list:
    """Each document the app's own site writes down for its record, a dict
    with a title and a date, as a mapping of each key to the value it is
    given. Empty when the site hands the record the provider's own answer,
    as USAA's does."""
    listed = []
    for site in sorted(app.glob("*_site.py")):
        for node in ast.walk(ast.parse(site.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.Dict):
                fields = {k.value: v for k, v in zip(node.keys, node.values)
                          if isinstance(k, ast.Constant)}
                if {"title", "date"} <= set(fields):
                    listed.append(fields)
    return listed


def builds_a_document_with_an_id(app: Path) -> bool:
    """An app that builds a Document with a document_id that is not left
    empty, wherever the id comes from."""
    tree = ast.parse(entry_of(app).read_text(encoding="utf-8-sig"))
    return any(isinstance(node, ast.Call) and ast.unparse(node.func) == "Document"
               and any(kw.arg == "document_id" and not is_empty(kw.value)
                       for kw in node.keywords)
               for node in ast.walk(tree))


def gives_the_providers_id(app: Path) -> bool:
    """An app that records a document under the provider's own id, found by
    a Document it builds with a document_id that is not left empty, reading
    a key its own site gives a value where the site writes the listed
    documents itself. Where the key cannot be followed, as FedEx, Stripe and
    UPS read an attribute of their own listed document, the app counts as
    one that builds a Document with an id. A Document handed an id here is
    not enough, since the tests below would then hold the app to a download
    its own listing never makes
    (test_an_app_whose_listing_gives_no_id_is_not_counted_as_keeping_one)."""
    tree = ast.parse(entry_of(app).read_text(encoding="utf-8-sig"))
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for node in ast.walk(fn):
            if not (isinstance(node, ast.Call) and ast.unparse(node.func) == "Document"):
                continue
            for kw in node.keywords:
                if kw.arg != "document_id" or is_empty(kw.value):
                    continue
                key = key_it_reads(kw.value, fn)
                listed = what_its_site_lists(app) if key else []
                if not listed or any(key in fields and not is_empty(fields[key])
                                     for fields in listed):
                    return True
    return False


WITH_IDS = [d for d in APPS if gives_the_providers_id(d)]


class NoBrowser:
    """sync_playwright() for a machine with no browser. Rename never needs
    one, so any attach or launch is counted and refused."""

    def __init__(self):
        self.asked = 0

        def refuse(*_a, **_kw):
            self.asked += 1
            raise Exception("connect ECONNREFUSED 127.0.0.1:9")
        self.chromium = SimpleNamespace(connect_over_cdp=refuse,
                                        launch_persistent_context=refuse,
                                        launch=refuse)

    def __call__(self):
        return self

    def start(self):
        return self

    def stop(self):
        return None


def load(app: Path):
    for name in [m for m in list(sys.modules)
                 if m.endswith(("_docs", "_receipts", "_site")) or m == "storage"]:
        del sys.modules[name]
    sys.path.insert(0, str(app))
    try:
        return importlib.import_module(entry_of(app).stem)
    finally:
        sys.path.pop(0)


class Home:
    """One app with a made-up config and output folder, built through its
    own code and run through its own main."""

    def __init__(self, app: Path, tmp_path: Path, monkeypatch, capsys):
        # What loading an app and its config sets in the core, put back
        # after, so no other test names files by this one's pattern.
        for name in ("_SPEC", "_FILENAME_PATTERN", "_PATTERN_OWNER", "_FILENAME_OWNER"):
            monkeypatch.setattr(core_storage, name, getattr(core_storage, name))
        self.app = app
        self.mod = load(app)
        self.capsys = capsys
        example = app / "config.example.json"
        config = json.loads(example.read_text(encoding="utf-8")) if example.exists() else {}
        if app.name == "atruvia":
            config["base_url"] = "https://bank.example"
        config.update({
            "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
            "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
            "delay_min_seconds": 0, "delay_max_seconds": 0, "default_start_date": "",
        })
        for key in ("filename_pattern", "filename_pattern_receipts",
                    "filename_pattern_statements"):
            config.pop(key, None)
        if app.name == "atruvia":
            # The real default is already ONE_NAME. Start with a different
            # pattern so the pattern-change test actually changes the name.
            config["filename_pattern"] = "{date:yyyy-mm-dd} {provider} {summary}"
        self.config = config
        self.cfg = tmp_path / "config.json"
        self._write_config()
        self.out = Path(config["output_dir"])
        self.browser = NoBrowser()
        import playwright.sync_api as sync_api
        monkeypatch.setattr(sync_api, "sync_playwright", self.browser)
        monkeypatch.setattr("time.sleep", lambda *_a, **_kw: None)
        monkeypatch.setattr("builtins.input", self._no_console)

    @staticmethod
    def _no_console(*_a, **_kw):
        raise EOFError

    def _write_config(self):
        self.cfg.write_text(json.dumps(self.config), encoding="utf-8")

    def set_pattern(self, pattern: str):
        """What the File names page saves."""
        self.config["filename_pattern"] = pattern
        self._write_config()

    def build(self):
        """The app as its own main builds it."""
        return self.mod.App(self.mod.build_parser().parse_args(["--config", str(self.cfg)]))

    def rename(self, *flags) -> str:
        """The app's own Rename, as the panel presses it, and what it said."""
        self.capsys.readouterr()
        try:
            self.mod.main(["--config", str(self.cfg), "--rename", *flags])
        except SystemExit:
            pass
        return " ".join(self.capsys.readouterr().out.split())

    def files(self) -> dict:
        """Every PDF under the output folder, by the bytes in it."""
        return {p.read_bytes(): p for p in self.out.rglob("*.pdf")}


@pytest.fixture
def home(request, tmp_path, monkeypatch, capsys):
    return Home(request.param, tmp_path, monkeypatch, capsys)


def body_of(account: str) -> bytes:
    return b"%PDF-1.4\n% the statement of account " + account.encode() + b"\n%%EOF\n"


# -- two documents of one date and one title -------------------------------------

TITLE = "Monthly Statement - September 12, 2026"


def document_for(home: Home, **fields):
    """Build a synthetic document with the identity its provider requires."""
    if home.app.name == "atruvia":
        # Atruvia always lists a native identity within an exact bank and
        # mailbox, even when the generic test needs no provider-issued id.
        bank = "bank.example"
        account = fields["account"]
        # The provider id is opaque, not a serialization of its title.
        # Even the half-character test has ordinary, distinct native ids.
        item = json.dumps(["document", account, fields.get("document_id") or
                           "fixture-id"], separators=(",", ":"))
        fields.update(bank=bank, mailbox=account, api_identity=True,
                      document_id=json.dumps([bank, item], separators=(",", ":")))
    return home.mod.Document(**fields)


def two_documents(home: Home, with_ids: bool = False, titles=(TITLE, TITLE),
                  summary="Monthly Statement"):
    """Two documents of one date for two accounts, of one title unless
    `titles` says otherwise, as this app's own Document class records them
    and told apart the way it tells them apart, by the account or by which
    of the day's documents of that title it is. With `with_ids`, each also
    has the provider's own id, as the app records one it is given. None
    when its key tells them apart by neither, so the app never holds both."""
    Document = home.mod.Document
    category = (home.config.get("document_types") or ["Statement"])[0]
    takes = inspect.signature(Document.__init__).parameters

    def make(account, title, occurrence=None):
        kw = dict(title=title, category=category, summary=summary, date=DATE,
                  account=account)
        if with_ids:
            kw["document_id"] = "DOC%s" % account
        if occurrence is not None:
            kw["occurrence"] = occurrence
        return document_for(home, **kw)

    pair = (make(ACCOUNTS[0], titles[0]), make(ACCOUNTS[1], titles[1]))
    if pair[0].key == pair[1].key and "occurrence" in takes:
        pair = (make(ACCOUNTS[0], titles[0], 0), make(ACCOUNTS[1], titles[1], 1))
    return pair if pair[0].key != pair[1].key else None


class Saving(BaseException):
    """Where an app's own download asked unique_path to save a document,
    raised at that moment so nothing after it, a page or a press, is
    reached. Not an Exception, so no handler of the app's can take it."""

    def __init__(self, path: Path):
        super().__init__(str(path))
        self.path = path


def where_its_download_saves(app, doc, filename: str) -> Path:
    """The path the app's own download_one gives this document, with what
    it hands unique_path to tell the file apart when its name is taken.
    Every download_one asks for its session and its folder before that,
    and the session is all of it that needs a page."""
    mod = sys.modules[type(app).__module__]

    def asked(*args, **kwargs):
        raise Saving(core_storage.unique_path(*args, **kwargs))

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(mod, "unique_path", asked)
        patch.setattr(app, "check_session", lambda *_a, **_kw: None)
        try:
            app.download_one(None, doc, filename)
        except Saving as saving:
            return saving.path
    raise AssertionError("%s's download_one saved the document nowhere" % mod.__name__)


def downloaded(app, doc, body: bytes = b"", *, path=None) -> Path:
    """One listed document then downloaded, written down by the app's own
    code, with a file where the app's own download saves it, under the
    name its run hands the download."""
    if app.discovery.get(doc.key) is None:
        listed = doc.to_dict()
        listed["state"] = State.DISCOVERED.value
        app.discovery.update(doc.key, listed, save=False)
    if path is None:
        name = core_storage.build_pdf_filename(doc.date, doc.summary, "", record=doc)
        path = where_its_download_saves(app, doc, name)
    path.write_bytes(body or body_of(doc.account))
    doc.pdf_path, doc.pdf_filename = str(path), path.name
    doc.downloaded_ok = True
    app._record(doc, State.COMPLETED)
    app._write_row(doc, "Downloaded", State.COMPLETED.value)
    return path


def saved(app):
    app.progress.save()
    app.discovery.save()


def each_file_is_its_own(home: Home, said: str, key: str, values):
    """Each file carries its own record's value and nothing of the other's,
    the index and the run state point at it, and nothing was lost or
    doubled."""
    files = home.files()
    assert sorted(files) == sorted(body_of(a) for a in ACCOUNTS), (
        "%s lost or doubled a file\n%s" % (home.app.name, said[-1500:]))
    app = home.build()
    rows = app.index_csv.read_all()
    for account, own, other in zip(ACCOUNTS, values, reversed(values)):
        path = files[body_of(account)]
        assert own in path.name and other not in path.name and "(2)" not in path.name, (
            "%s named the file of %s %r\n%s" % (home.app.name, own, path.name, said[-1500:]))
        records = [r for r in app.progress.data.values()
                   if isinstance(r, dict) and r.get(key) == own]
        assert len(records) == 1 and Path(records[0]["pdf_path"]) == path, (
            "%s's run state does not point at the file of %s" % (home.app.name, own))
        assert [r for r in rows if Path(r["PDF Full Path"]) == path], (
            "%s's index does not point at the file of %s" % (home.app.name, own))
    assert home.browser.asked == 0, "Rename reached for a browser"


# -- every app that renames through the core ---------------------------------------

def test_there_are_apps_to_check():
    """Every app, found by what it does. Not a check that passes because it
    found nobody."""
    assert len(APPS) >= 61, IDS
    assert {"amfam", "citi", "target", "wellsfargo"} <= set(IDS)
    # Eleven, since AAFMAA stopped keeping its View control's postback name
    # as an id, and four apps whose listings give no id are no longer
    # counted (test_an_app_whose_listing_gives_no_id_is_not_counted_as_keeping_one).
    assert len(WITH_IDS) >= 11 and {"capitalone", "schwab", "usaa"} <= {
        d.name for d in WITH_IDS}, [d.name for d in WITH_IDS]


def test_an_app_whose_listing_gives_no_id_is_not_counted_as_keeping_one():
    """Four apps build a Document with a document_id, and the rule finds
    that their own sites never give the key it reads a value. Vanguard's
    site hands the statement's id over as statement_id where its record
    reads document_id. Chase's and U.S. Bank's sites write their rows with
    an empty documentId, and Navy Federal's with none (the method of its
    own that reads one is never called). The tests here that handed the
    four an id held their downloads and Rename to what never happens, a
    second file told apart by the end of an id where it is given " (2)".

    Every other app that builds a Document with an id is still counted, so
    an app the rule leaves out by mistake fails here, rather than quietly
    leaving the tests of an id."""
    never = {"chase", "navyfederal", "usbank", "vanguard"}
    assert never <= set(IDS), IDS
    with_ids = {d.name for d in WITH_IDS}
    assert with_ids | never == {d.name for d in APPS if builds_a_document_with_an_id(d)}, (
        sorted(with_ids))
    assert not never & with_ids, sorted(with_ids)
    assert not never & {d.name for d in RELISTS}, [d.name for d in RELISTS]


@pytest.mark.parametrize("home", WITH_IDS, ids=[d.name for d in WITH_IDS], indirect=True)
def test_a_document_known_by_the_providers_id_is_renamed_for_its_own_record(home):
    """A record under the provider's own id was keyed by that id here, and
    its row, which carries no id, by its date and title, so Rename never
    found it, and a pattern's account, number or kind never reached a file
    these apps had already downloaded."""
    app = home.build()
    pair = two_documents(home, with_ids=True)
    assert pair is not None
    for doc in pair:
        downloaded(app, doc)
    saved(app)
    home.set_pattern(PATTERN)
    said = home.rename("--apply")
    assert RENAMED_BOTH in said, said[-1500:]
    each_file_is_its_own(home, said, "account", ACCOUNTS)
    for account in ACCOUNTS:
        assert "DOC" + account in home.files()[body_of(account)].name


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_pattern_change_renames_each_file_for_its_own_record(home):
    app = home.build()
    if hasattr(home.mod, "Document"):
        pair = two_documents(home)
        if pair is None:
            pytest.skip("its key is the date and the title alone, so it never "
                        "holds two documents of one date and title")
        for doc in pair:
            downloaded(app, doc)
        key, values = "account", ACCOUNTS
    else:
        values = tuple("ORD" + a for a in ACCOUNTS)
        for number in values:
            purchased(home, app, number)
        key = "order_number"
    saved(app)
    home.set_pattern(PATTERN)
    said = home.rename("--apply")
    assert RENAMED_BOTH in said, said[-1500:]
    each_file_is_its_own(home, said, key, values)


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_name_a_deleted_file_freed_is_never_given_its_old_document(home):
    """An earlier release gave a deleted file's name to a later document
    of the same day and summary. Both rows and records name the one file,
    which holds the later document. Rename keeps it from being named for
    the deleted one."""
    app = home.build()
    a_freed_name_taken(home, app)
    old = ACCOUNTS[0] if hasattr(home.mod, "Document") else "ORD" + ACCOUNTS[0]
    saved(app)
    home.set_pattern(PATTERN)
    said = home.rename("--apply")
    files = home.files()
    assert list(files) == [body_of(ACCOUNTS[1])], said[-1500:]
    assert old not in files[body_of(ACCOUNTS[1])].name, (
        "%s named the later document's file %r for the deleted one\n%s"
        % (home.app.name, files[body_of(ACCOUNTS[1])].name, said[-1500:]))
    assert home.browser.asked == 0, "Rename reached for a browser"


def a_freed_name_taken(home: Home, app):
    """A deleted file's name as an earlier release gave it to another
    document. Return the reused path and what tells the rows apart."""
    if hasattr(home.mod, "Document"):
        first, later = two_documents(home, titles=(TITLE, OTHER_TITLE))
        path = downloaded(app, first)
        path.unlink()
        downloaded(app, later, path=path)
        return path, [("Document Title", first.title), ("Document Title", later.title)]
    numbers = ["ORD" + a for a in ACCOUNTS]
    path = purchased(home, app, numbers[0])
    path.unlink()
    purchased(home, app, numbers[1], path=path)
    return path, [("Order or Receipt Number", n) for n in numbers]


def rows_gone(app, column: str, value: str) -> None:
    """Every row of one document or purchase taken out of the index and the
    order history, as when the index was open in Excel through its run and
    only its progress record was written."""
    for csv in (app.index_csv, getattr(app, "order_csv", None)):
        if csv is None:
            continue
        rows = csv.read_all()
        kept = [r for r in rows if (r.get(column) or "").strip() != value]
        assert len(kept) < len(rows) or csv is not app.index_csv, "no row to take out"
        csv.rewrite(kept, backup=False)


def keeps_its_name(home: Home, path: Path, said: str):
    files = home.files()
    assert list(files) == [body_of(ACCOUNTS[1])], said[-1500:]
    assert files[body_of(ACCOUNTS[1])] == path, (
        "%s renamed %r, which two documents' records name, to %r\n%s"
        % (home.app.name, path.name, files[body_of(ACCOUNTS[1])].name, said[-1500:]))
    app = home.build()
    assert [Path(r["PDF Full Path"]) for r in app.index_csv.read_all()] == [path]
    assert home.browser.asked == 0, "Rename reached for a browser"


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_freed_name_whose_later_owner_kept_only_its_record_keeps_its_name(home):
    """The later one's rows never reached the index, and its record alone
    says it holds the file. Two records then name the file, the row is the
    deleted one's, and Rename named the later one's file for the deleted
    one, the Walmart probe's "2026-05-14 Unsure Purchase.pdf" offered
    "2026-05-14 Walmart Lamp Receipt.pdf". Whose file it is cannot be told,
    so it keeps its name."""
    app = home.build()
    path, owners = a_freed_name_taken(home, app)
    rows_gone(app, *owners[1])
    saved(app)
    home.set_pattern(PATTERN)
    said = home.rename("--apply")
    keeps_its_name(home, path, said)


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_freed_name_whose_first_owner_kept_only_its_record_keeps_its_name(home):
    """The same with the deleted one's rows gone instead. Its record still
    names the file, so the records say two documents hold it. Rename named
    the file for the later one here, which was right, but the records read
    exactly as they do in the case above with the two swapped (a row of one
    and a record of each), so whose file it is cannot be told from them
    either, and it keeps its name."""
    app = home.build()
    path, owners = a_freed_name_taken(home, app)
    rows_gone(app, *owners[0])
    saved(app)
    home.set_pattern(PATTERN)
    said = home.rename("--apply")
    keeps_its_name(home, path, said)


def invoiced(home: Home, app, number: str, which: int, *, paths=()) -> Path:
    """One Target order split into two invoices, saved and written down as
    its own _place_invoice and _file_invoices write one, its record naming
    invoice `which` and the order's invoices both, and one index row for
    that invoice. The first invoice's file."""
    p = home.mod.Purchase(purchase_type=ONLINE, purchase_date=DATE, order_number=number,
                          total="$%s.00" % number[-2:], summary="Household Goods",
                          document_type="Invoice", confidence="High")
    files = []
    for part in (1, 2):
        if paths:
            path = paths[part - 1]
        else:
            name = core_storage.build_pdf_filename(DATE, p.summary, "Invoice", part=(part, 2),
                                                   record=p)
            path = core_storage.unique_path(app.paths.invoices, name,
                                            app.config["max_path_length"],
                                            distinguisher=number)
        path.write_bytes(body_of("%s part %d" % (number[3:], part)))
        files.append(path)
    p.pdf_path, p.pdf_filename = str(files[which - 1]), files[which - 1].name
    app._record_state(p, State.PDF_VERIFIED, extra={
        "downloaded_ok": True, "receipt_count": 2,
        "invoices": [{"file": str(f), "part": "%d of 2" % (k + 1), "number": "",
                      "kept": True, "names": True, "size": 1, "pages": 1}
                     for k, f in enumerate(files)]})
    app._write_csv_rows(p, "Downloaded", State.COMPLETED.value)
    return files[0]


@pytest.mark.parametrize("home", [REPO / "apps" / "target"], ids=["target"], indirect=True)
def test_a_freed_invoice_name_another_orders_invoices_name_keeps_its_name(home):
    """Target keeps each invoice of an order split into several in its
    record's invoices and only one of them in pdf_path and the order's
    index row. A later order's first invoice took the name the deleted
    order's first invoice freed, while the later order's record names its
    second invoice, and its row never reached the index. Only the deleted
    order's record named the file by pdf_path, so Rename named the later
    order's invoice for the deleted order."""
    app = home.build()
    invoiced(home, app, "ORD" + ACCOUNTS[0], which=1)
    paths = sorted(app.paths.invoices.glob("*.pdf"))
    for f in paths:
        f.unlink()
    first = invoiced(home, app, "ORD" + ACCOUNTS[1], which=2, paths=paths)
    rows_gone(app, "Order or Receipt Number", "ORD" + ACCOUNTS[1])
    saved(app)
    home.set_pattern(PATTERN)
    said = home.rename("--apply")
    files = home.files()
    assert files[body_of("%s part 1" % ACCOUNTS[1])] == first, (
        "Target renamed the later order's invoice %r to %r\n%s"
        % (first.name, files[body_of("%s part 1" % ACCOUNTS[1])].name, said[-1500:]))
    assert home.browser.asked == 0, "Rename reached for a browser"


def purchased(home: Home, app, number: str, body: bytes = b"",
              summary: str = "Household Goods", *, path=None) -> Path:
    """One purchase listed then downloaded, written down by the app's own
    code, of one day and one summary with the other, under its own order
    number."""
    Purchase = home.mod.Purchase
    kind = next(k for k in (ONLINE, IN_STORE) if routes(app, k))
    p = Purchase(purchase_type=kind, purchase_date=DATE, order_number=number,
                 total="$%s.00" % number[-2:], summary=summary,
                 document_type="Receipt", confidence="High")
    listed = p.to_dict()
    listed["state"] = State.DISCOVERED.value
    app.discovery.update(p.key, listed, save=False)
    if path is None:
        name = core_storage.build_pdf_filename(p.purchase_date, p.summary, p.document_type,
                                               record=p)
        path = core_storage.unique_path(app.paths.folder_for(p.purchase_type, p.document_type),
                                        name, app.config["max_path_length"],
                                        distinguisher=p.order_number)
    path.write_bytes(body or body_of(number[3:]))
    p.pdf_path, p.pdf_filename = str(path), path.name
    app._record_state(p, State.COMPLETED, extra={"downloaded_ok": True})
    app._write_csv_rows(p, "Downloaded", State.COMPLETED.value)
    return path


def routes(app, kind: str) -> bool:
    try:
        app.paths.folder_for(kind)
        return True
    except KeyError:
        return False


# -- American Family and Citi, from their own listing ------------------------------

# How each one's site titles a statement it lists (amfam_site._documents_shown,
# citi_site.collect_download_docs), with the bill's or the card's account part
# beside the title rather than in it.
TITLED = {"amfam": "Account Statement - %s", "citi": "Monthly Statement - %s"}


def listed_and_downloaded(home: Home):
    """Both bills' statements of one day, listed by the app's own discovery
    code from what its site hands it, then downloaded."""
    app = home.build()
    site = home.mod.site
    title = TITLED[home.app.name] % site._human_date(DATE)
    for account in ACCOUNTS:
        raw = site.RawDoc(title=title, account=account, date_text=DATE,
                          href="acct-%s" % account)
        assert app._record_rawdoc(raw, "https://example.invalid/statements") == 1
    docs = [home.mod.Document.from_dict(rec) for rec in app.discovery.data.values()]
    assert len(docs) == 2 and docs[0].title == docs[1].title == title
    for doc in docs:
        assert doc.account in doc.summary, "the summary is where the account part shows"
        downloaded(app, doc)
    saved(app)
    return docs


@pytest.mark.parametrize("home", [REPO / "apps" / n for n in TITLED], ids=list(TITLED),
                         indirect=True)
def test_a_rename_preview_offers_nothing_for_two_bills_of_one_day(home):
    """The reviewer's case. Each file was already named for its own bill,
    and the preview offered to give the first the second bill's account
    part."""
    listed_and_downloaded(home)
    before = sorted(p.name for p in home.files().values())
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert sorted(p.name for p in home.files().values()) == before


@pytest.mark.parametrize("home", [REPO / "apps" / n for n in TITLED], ids=list(TITLED),
                         indirect=True)
def test_a_pattern_change_keeps_each_bill_in_its_own_file_name(home):
    listed_and_downloaded(home)
    home.set_pattern(PATTERN)
    said = home.rename("--apply")
    assert RENAMED_BOTH in said, said[-1500:]
    each_file_is_its_own(home, said, "account", ACCOUNTS)


@pytest.mark.parametrize("home", [REPO / "apps" / n for n in TITLED], ids=list(TITLED),
                         indirect=True)
def test_a_bill_taken_again_beside_one_that_failed_keeps_its_own_account(home):
    """Download again took a second copy of the first bill beside its first,
    and the second bill's capture failed, each written down by the app's own
    code as its run writes them, from what discovery listed. The first
    bill's record then names its new copy and the second bill's names no
    file, and Rename offered the first copy the second bill's account."""
    listed_and_downloaded(home)
    app = home.build()
    listed = {r["account"]: home.mod.Document.from_dict(r) for r in app.discovery.data.values()}
    again = body_of(ACCOUNTS[0]).replace(b"%%EOF", b"taken again\n%%EOF")
    downloaded(app, listed[ACCOUNTS[0]], body=again)
    failed = listed[ACCOUNTS[1]]
    app._record(failed, State.FAILED, notes="Could not capture the document PDF")
    app._write_row(failed, "Capture failed", State.FAILED.value)
    saved(app)
    bills = {body_of(ACCOUNTS[0]): ACCOUNTS, again: ACCOUNTS,
             body_of(ACCOUNTS[1]): tuple(reversed(ACCOUNTS))}

    before = {body: p.name for body, p in home.files().items()}
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    home.set_pattern(PATTERN)
    said = home.rename("--apply")
    after = {body: p.name for body, p in home.files().items()}
    assert sorted(after) == sorted(before) == sorted(bills), said[-1500:]
    for body, (own, other) in bills.items():
        assert other not in after[body], (
            "%s named a file of %s %r\n%s" % (home.app.name, own, after[body], said[-1500:]))
    # The new copy is named for its own record, so it carries the account
    # twice, from the pattern's account field and from the summary.
    assert after[again].count(ACCOUNTS[0]) == 2, after[again]
    assert home.browser.asked == 0, "Rename reached for a browser"


# -- the second of two files of one name -------------------------------------------

# A pattern under which two documents of one day and one summary want one
# name, and not the name either has.
ONE_NAME = "{date:yyyy-mm-dd} {summary}"
OTHER_TITLE = "Statement - September 12, 2026"
NEVER_TWO = "its key never tells two documents of one day and one summary apart"


def two_of_one_name(home: Home, app):
    """Two files that wanted one name, the second saved beside the first
    the way the app's download saves it, each holding its own account's
    bytes. A document carries the provider's id where the app records one.
    Two documents of one title where the app's key tells them apart, and of
    two titles where it does not, as Wealthfront's keeps a document by its
    date and title alone. None when its key tells them apart by neither."""
    if not hasattr(home.mod, "Document"):
        return [purchased(home, app, "ORD" + a) for a in ACCOUNTS]
    pair = documents_wanting_one_name(home)
    if pair is None:
        return None
    return [downloaded(app, doc, body_of(account) if home.app.name == "atruvia" else b"")
            for doc, account in zip(pair, ACCOUNTS)]


def documents_wanting_one_name(home: Home):
    """Two distinct records whose full paths, not just basenames, collide."""
    if home.app.name == "atruvia":
        # Separate mailboxes have separate folders. To test a real collision,
        # use two different native documents in the same mailbox instead.
        category = (home.config.get("document_types") or ["Statement"])[0]
        return tuple(document_for(
            home, category=category, title=TITLE, summary="Monthly Statement",
            date=DATE, account=ACCOUNTS[0], document_id="DOC" + account)
            for account in ACCOUNTS)
    with_ids = home.app in WITH_IDS
    return (two_documents(home, with_ids=with_ids)
            or two_documents(home, with_ids=with_ids, titles=(TITLE, OTHER_TITLE)))


def added_to(plain: str, told: str) -> str:
    """What the second file's name adds to the name both wanted, the end of
    an id, an order number or " (2)"."""
    stem = plain[:-len(".pdf")]
    assert told.startswith(stem + " ") and told.endswith(".pdf"), (plain, told)
    return told[len(stem):-len(".pdf")]


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_preview_offers_nothing_for_a_second_file_its_download_told_apart(home):
    """The second of two documents of one day and one summary was saved with
    the end of its id in its name, and under the very pattern it was saved
    by, the preview offered to rename it to " (2)"."""
    app = home.build()
    files = two_of_one_name(home, app)
    if files is None:
        pytest.skip(NEVER_TWO)
    first, second = files
    added = added_to(first.name, second.name)
    if home.app in WITH_IDS or not hasattr(home.mod, "Document"):
        assert added != " (2)", (
            "%s's download told %r apart by nothing" % (home.app.name, second.name))
    saved(app)
    before = sorted(p.name for p in home.files().values())
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert sorted(p.name for p in home.files().values()) == before
    assert home.browser.asked == 0, "Rename reached for a browser"


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_pattern_giving_two_files_one_name_tells_the_second_apart_as_its_download_did(home):
    """A new pattern can give two documents one name that neither had. The
    second is told apart by what its download told it apart by, as a
    download into a folder holding the first would be, and a second Rename
    has nothing left to do. It was given " (2)", and the next Rename
    offered to rename it again."""
    app = home.build()
    files = two_of_one_name(home, app)
    if files is None:
        pytest.skip(NEVER_TWO)
    added = added_to(files[0].name, files[1].name)
    saved(app)
    home.set_pattern(ONE_NAME)
    said = home.rename("--apply")
    assert RENAMED_BOTH in said, said[-1500:]
    after = {body: p.name for body, p in home.files().items()}
    plain = after[body_of(ACCOUNTS[0])]
    assert after[body_of(ACCOUNTS[1])] == plain[:-len(".pdf")] + added + ".pdf", (
        "%s named the second file %r\n%s" % (home.app.name, after[body_of(ACCOUNTS[1])],
                                             said[-1500:]))
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert home.browser.asked == 0, "Rename reached for a browser"


# -- the old copy Download again leaves --------------------------------------------

# The second document's bytes as Download again takes it a second time.
AGAIN = body_of(ACCOUNTS[1]).replace(b"%%EOF", b"taken again\n%%EOF")


def taken_again(home: Home, app):
    """Two files that wanted one name, then Download again taking the second
    document again, saved beside its first copy by the app's own download
    and written down by its own code, so the record names the new copy and
    no record names the old one. The first file, the old copy and the new,
    or None when its key never tells two documents of one day and one
    summary apart."""
    if not hasattr(home.mod, "Document"):
        first, old = [purchased(home, app, "ORD" + a) for a in ACCOUNTS]
        return first, old, purchased(home, app, "ORD" + ACCOUNTS[1], body=AGAIN)
    pair = documents_wanting_one_name(home)
    if pair is None:
        return None
    first, old = [downloaded(app, doc, body_of(account) if home.app.name == "atruvia" else b"")
                  for doc, account in zip(pair, ACCOUNTS)]
    return first, old, downloaded(app, pair[1], body=AGAIN)


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_preview_offers_nothing_for_the_old_copy_download_again_left(home):
    """Download again saved the second document as "... OC2222 (2).pdf"
    beside "... OC2222.pdf", and its record names the new copy. No record
    names the old one and two share its date and title, so whose it is
    cannot be told, and under the very pattern it was saved by the preview
    offered to rename it to "... (2).pdf" (#43, #49)."""
    app = home.build()
    files = taken_again(home, app)
    if files is None:
        pytest.skip(NEVER_TWO)
    first, old, new = files
    added = added_to(first.name, old.name)
    if home.app in WITH_IDS or not hasattr(home.mod, "Document"):
        assert added != " (2)", (
            "%s's download told %r apart by nothing" % (home.app.name, old.name))
        assert new.name == old.name[:-len(".pdf")] + " (2).pdf", (old.name, new.name)
    saved(app)
    before = sorted(p.name for p in home.files().values())
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert sorted(p.name for p in home.files().values()) == before
    assert home.browser.asked == 0, "Rename reached for a browser"


@pytest.mark.parametrize("home", APPS, ids=IDS, indirect=True)
def test_a_pattern_change_keeps_what_the_old_copy_was_told_apart_by(home):
    """Under a pattern giving every file one name, the old copy keeps the end
    of the id its name carries and the new copy follows it, the names three
    downloads into an empty folder would give. The old copy was given
    " (2)", which says nothing of which document it is."""
    app = home.build()
    files = taken_again(home, app)
    if files is None:
        pytest.skip(NEVER_TWO)
    first, old, new = files
    added_old, added_new = added_to(first.name, old.name), added_to(first.name, new.name)
    saved(app)
    home.set_pattern(ONE_NAME)
    said = home.rename("--apply")
    assert "Renamed 3 file(s)" in said, said[-1500:]
    after = {body: p.name for body, p in home.files().items()}
    stem = after[body_of(ACCOUNTS[0])][:-len(".pdf")]
    assert (after[body_of(ACCOUNTS[1])], after[AGAIN]) == (
        stem + added_old + ".pdf", stem + added_new + ".pdf"), (
        "%s named the two copies %r\n%s" % (
            home.app.name, (after[body_of(ACCOUNTS[1])], after[AGAIN]), said[-1500:]))
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert home.browser.asked == 0, "Rename reached for a browser"


def relists_with_a_new_id(app: Path):
    """The name of the app's method that writes the provider's id a later
    listing gives a known document over the one its discovery record holds,
    found by a call updating discovery with a document_id, or None."""
    tree = ast.parse(entry_of(app).read_text(encoding="utf-8-sig"))
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef):
            continue
        for node in ast.walk(fn):
            if (isinstance(node, ast.Call) and ast.unparse(node.func) == "self.discovery.update"
                    and len(node.args) == 2 and isinstance(node.args[1], ast.Dict)
                    and any(isinstance(k, ast.Constant) and k.value == "document_id"
                            for k in node.args[1].keys)):
                return fn.name
    return None


# An app whose listing gives no id has none to write over another.
RELISTS = [d for d in WITH_IDS if relists_with_a_new_id(d)]
# A File names pattern without the summary, under which these apps'
# statements of one day share a name, since their summaries carry the
# account.
NO_SUMMARY = "{date:yyyy-mm-dd} {provider}"


def test_there_are_apps_that_write_a_new_id_over_an_old_one():
    assert {"capitalone", "schwab"} <= {d.name for d in RELISTS}, RELISTS


def listing(app, name: str):
    """The app's own method that writes down a document its list gives it,
    taking a listed document's fields as a dict."""
    method = getattr(app, name)
    # Only what the method has no default for, so one telling whether the
    # listing surely named the document keeps its own answer.
    others = [set() for p in list(inspect.signature(method).parameters.values())[1:]
              if p.default is p.empty]
    return lambda fields: method(dict(fields), *others)


@pytest.mark.parametrize("home", RELISTS, ids=[d.name for d in RELISTS], indirect=True)
def test_an_id_a_later_listing_gives_never_moves_a_file_its_download_told_apart(home):
    """Capital One and Schwab keep a document under its account,
    date, title and place, and a later listing that gives it another id
    writes that over the one in discovery, where progress keeps the one its
    download told the file apart by. Rename read the newer one, so the
    preview offered to rename "... OC2222.pdf" to "... OC9999.pdf", and the
    newer one can be another statement's where the listing's order
    changed."""
    home.set_pattern(NO_SUMMARY)
    app = home.build()
    lists = listing(app, relists_with_a_new_id(home.app))
    pair = two_documents(home, with_ids=True)
    for doc in pair:
        assert lists(doc.to_dict()) == 1, "the app's own listing kept no record"
    listed = [home.mod.Document.from_dict(app.discovery.get(doc.key)) for doc in pair]
    first, second = [downloaded(app, doc) for doc in listed]
    assert added_to(first.name, second.name) != " (2)", second.name
    saved(app)

    app = home.build()
    listing(app, relists_with_a_new_id(home.app))(
        dict(listed[1].to_dict(), document_id="DOC9999"))
    assert app.discovery.get(listed[1].key)["document_id"] == "DOC9999", (
        "the later listing wrote no new id, so this shows nothing")
    saved(app)

    before = sorted(p.name for p in home.files().values())
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert sorted(p.name for p in home.files().values()) == before


# A File names pattern naming each file for the provider's id.
NUMBERED = "{date:yyyy-mm-dd} {provider} {summary} {number}"


@pytest.mark.parametrize("home", RELISTS, ids=[d.name for d in RELISTS], indirect=True)
def test_an_id_a_later_listing_gives_never_renames_a_file_named_for_its_id(home):
    """Under a pattern with {number}, each file is named for the id its
    record held when it was saved. A later listing that gives each document
    another id writes those over the ones in discovery, and Rename read the
    newer ones, so the Rename after that Discover offered to rename every
    file. Schwab says its ids are not stable from one listing to the next."""
    home.set_pattern(NUMBERED)
    app = home.build()
    lists = listing(app, relists_with_a_new_id(home.app))
    pair = two_documents(home, with_ids=True)
    for doc in pair:
        assert lists(doc.to_dict()) == 1, "the app's own listing kept no record"
    listed = [home.mod.Document.from_dict(app.discovery.get(doc.key)) for doc in pair]
    for doc in listed:
        assert doc.document_id in downloaded(app, doc).name
    saved(app)

    app = home.build()
    lists = listing(app, relists_with_a_new_id(home.app))
    for doc, new in zip(listed, ("DOC8888", "DOC9999")):
        lists(dict(doc.to_dict(), document_id=new))
        assert app.discovery.get(doc.key)["document_id"] == new, (
            "the later listing wrote no new id, so this shows nothing")
    saved(app)

    before = sorted(p.name for p in home.files().values())
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert sorted(p.name for p in home.files().values()) == before


@pytest.mark.parametrize("home", RELISTS, ids=[d.name for d in RELISTS], indirect=True)
def test_a_summary_learned_later_reaches_the_file_while_its_id_stays_as_saved(home):
    """Only which document a file holds is read as it was saved. A summary
    discovery holds now, as an app writes one it has learned to read better
    (Vanguard does on every listing), still names the file."""
    home.set_pattern(NUMBERED)
    app = home.build()
    lists = listing(app, relists_with_a_new_id(home.app))
    pair = two_documents(home, with_ids=True)
    for doc in pair:
        lists(doc.to_dict())
    listed = [home.mod.Document.from_dict(app.discovery.get(doc.key)) for doc in pair]
    for doc in listed:
        downloaded(app, doc)
    saved(app)

    app = home.build()
    lists = listing(app, relists_with_a_new_id(home.app))
    for doc, new in zip(listed, ("DOC8888", "DOC9999")):
        lists(dict(doc.to_dict(), document_id=new))
        app.discovery.update(doc.key, {"summary": "Quarterly Statement"}, save=False)
    saved(app)

    said = home.rename("--apply")
    assert RENAMED_BOTH in said, said[-1500:]
    for doc in listed:
        name = home.files()[body_of(doc.account)].name
        assert "Quarterly Statement" in name and doc.document_id in name, (
            "%s named the file of %s %r\n%s" % (home.app.name, doc.document_id, name,
                                               said[-1500:]))


@pytest.mark.parametrize("home", RELISTS, ids=[d.name for d in RELISTS], indirect=True)
def test_a_file_saved_with_no_id_takes_none_a_later_listing_gives(home):
    """A document listed with no id was saved under a name with none, and
    its download told it apart by none. A later listing that gives it one
    writes it into discovery, and an id that is not stable would rename the
    file again after every Discover, so it keeps the name it was saved by."""
    home.set_pattern(NUMBERED)
    app = home.build()
    lists = listing(app, relists_with_a_new_id(home.app))
    pair = two_documents(home)
    for doc in pair:
        lists(doc.to_dict())
    listed = [home.mod.Document.from_dict(app.discovery.get(doc.key)) for doc in pair]
    for doc in listed:
        assert not doc.document_id
        downloaded(app, doc)
    saved(app)

    app = home.build()
    lists = listing(app, relists_with_a_new_id(home.app))
    for doc, new in zip(listed, ("DOC8888", "DOC9999")):
        lists(dict(doc.to_dict(), document_id=new))
        assert app.discovery.get(doc.key)["document_id"] == new, (
            "the later listing wrote no id, so this shows nothing")
    saved(app)

    before = sorted(p.name for p in home.files().values())
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert sorted(p.name for p in home.files().values()) == before


# -- a later listing, through Capital One's and Schwab's own Discover ---------------
#
# Each app's own Discover, Run and download run here. Only what the provider
# answers is stood in, the list it gives and a PDF for an id. These two find
# a document again by its place among those of one type, title, date and
# account, since their ids are opaque (Schwab's README says not stable), and
# a document's file holds whichever document stood in its place when it was
# downloaded. Vanguard's code writes an id over the old one too, but its
# listing hands the statement's id over as statement_id, which its record
# never reads, so no Vanguard record holds an id to write over.

PAGE = SimpleNamespace(url="about:blank")
STATEMENT = "Monthly Statement"


def pdf_of(document_id: str) -> bytes:
    """A PDF that opens, with a page, carrying which document it is."""
    import io

    from pypdf import PdfWriter
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_metadata({"/Subject": "document %s" % document_id})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue().ljust(4000, b" ")


def whose(body: bytes) -> str:
    """The id of the document whose PDF this is."""
    return body.split(b"(document ", 1)[1].split(b")", 1)[0].decode()


class CapitalOne:
    """What Capital One answers, a bank account's statements of one day."""

    def __init__(self, site, monkeypatch):
        self.ids = []
        monkeypatch.setattr(site, "ensure_documents", lambda page: True)
        monkeypatch.setattr(site, "_fetch_json", self._json)
        monkeypatch.setattr(site, "fetch_pdf",
                            lambda page, doc_type, ref, rec: (200, pdf_of(rec["document_id"])))
        self.site = site

    def _json(self, page, url, headers, body=None):
        listed = []
        if url == self.site.API["search"]:
            listed = [{"documentId": i, "documentType": self.site.TYPE_BANK_STATEMENT,
                       "documentCategory": "STATEMENT", "documentName": STATEMENT,
                       "documentDate": DATE, "description": "360 Checking...1111",
                       "account": {"accountReferenceId": "REF1111"}} for i in self.ids]
        return {"status": 200, "body": {"documents": listed}}


class Schwab:
    """What Schwab answers, a brokerage account's statements of one day."""

    def __init__(self, site, monkeypatch):
        self.ids = []
        monkeypatch.setattr(site, "ensure_statements", lambda page: True)
        monkeypatch.setattr(site, "_gateway_call", self._call)
        monkeypatch.setattr(site, "fetch_pdf", lambda page, doc: (200, pdf_of(doc["documentId"])))
        self.site = site

    def _call(self, page, url, headers, post_body=None):
        if url == self.site.API["accounts"]:
            body = {"accountSelectorData": {"brokerageAccountList": {"brokerageAccounts": [
                {"id": "11111111", "nickName": "Brokerage"}]}}}
        else:
            body = {"documents": [
                {"documentId": i, "documentName": STATEMENT, "type": self.site.TYPE_STATEMENTS,
                 "onDemandDocumentType": self.site.TYPE_STATEMENTS,
                 "date": "%s/%s/%s" % (DATE[5:7], DATE[8:], DATE[:4]),
                 "accountDisplayName": "1111-1111"} for i in self.ids]}
        return {"status": 200, "body": body}


PROVIDERS = {"capitalone": CapitalOne, "schwab": Schwab}
LISTED = [REPO / "apps" / name for name in PROVIDERS]


def test_capital_one_and_schwab_are_among_the_apps_writing_a_new_id_over_an_old_one():
    assert set(LISTED) <= set(RELISTS), RELISTS


def run_all(home: Home, answers, ids) -> dict:
    """The app's own Discover and then its own downloads, while the provider
    lists these ids in this order, and every file by whose PDF it holds."""
    answers.ids = list(ids)
    app = home.build()
    app.page = lambda: PAGE
    app._on_its_site = lambda: PAGE
    app.check_session = lambda *_a, **_kw: None
    app.cmd_discover(quiet=True)
    app.process(app._select(limit=0))
    saved(app)
    return {whose(p.read_bytes()): p.name for p in home.out.rglob("*.pdf")}


def ids_now(home: Home) -> dict:
    """Each saved document's id as its download had it, with the one
    discovery holds for it now."""
    app = home.build()
    return {rec["document_id"]: app.discovery.get(key)["document_id"]
            for key, rec in app.progress.data.items() if isinstance(rec, dict)}


@pytest.mark.parametrize("home", LISTED, ids=list(PROVIDERS), indirect=True)
def test_a_later_listing_never_names_a_file_for_another_id(home, monkeypatch):
    """Two statements of one day, one title and one account, each named for
    the id it was saved under. Before each document was taken by its own id,
    a listing in the other order wrote each record's id over with the other
    statement's, and Rename offered to name each file for the statement it
    does not hold. Such an archive is written here by hand, since a listing
    no longer leaves one. Listed again with new ids, Rename offered to
    rename every file. With ids that do not last, a third statement listed
    beside the two is left for a person rather than taken, so the files are
    still the two."""
    answers = PROVIDERS[home.app.name](home.mod.site, monkeypatch)
    home.set_pattern(NUMBERED)
    files = run_all(home, answers, ["ST0001", "ST0002"])
    assert sorted(files) == ["ST0001", "ST0002"]
    for document_id, name in files.items():
        assert document_id in name, name

    app = home.build()
    first, second = (key for key, rec in app.progress.data.items()
                     if isinstance(rec, dict) and rec.get("document_id") in ("ST0001", "ST0002"))
    swapped = {first: app.progress.data[second]["document_id"],
               second: app.progress.data[first]["document_id"]}
    for key, document_id in swapped.items():
        app.discovery.update(key, {"document_id": document_id}, save=False)
    app.discovery.save()
    assert ids_now(home) == {"ST0001": "ST0002", "ST0002": "ST0001"}, (
        "the archive written by hand holds no other id, so this shows nothing")
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]

    files = run_all(home, answers, ["ST0003", "ST0004", "ST0005"])
    assert sorted(files) == ["ST0001", "ST0002"], files
    for document_id, name in files.items():
        assert document_id in name, name
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    said = home.rename("--apply")
    assert {whose(p.read_bytes()): p.name for p in home.out.rglob("*.pdf")} == files, (
        said[-1500:])


# -- PayPal's business statements, told apart by their first days -------------------

PAYPAL = REPO / "apps" / "paypal"
FIRST_DAYS = ("2026-08-10", "2026-08-15")
LAST_DAY = "2026-08-31"


def business_statements(home: Home):
    """Two of PayPal's business statements ending on one day, listed by its
    own code from the days its list gives, as paypal_site.listing_of hands
    them over, then downloaded, each holding its own first day's bytes."""
    app = home.build()
    site = home.mod.site
    for first in FIRST_DAYS:
        period = site.Period(start=first, end=LAST_DAY)
        raw = site.RawDoc(title=period.title(), date_text=period.date, href=period.href(),
                          text="PayPal " + period.title(), period=period.covers())
        assert app._record_rawdoc(raw, "https://example.invalid/reports") == 1
    files = []
    for rec in list(app.discovery.data.values()):
        doc = home.mod.Document.from_dict(rec)
        files.append(downloaded(app, doc, body=body_of(site.business_ref(doc.href).start)))
    saved(app)
    first, second = files
    assert second.name == first.name[:-len(".pdf")] + " " + FIRST_DAYS[1] + ".pdf", (
        "the download no longer tells the second apart by its first day", second.name)
    return files


@pytest.mark.parametrize("home", [PAYPAL], ids=["paypal"], indirect=True)
def test_a_preview_offers_nothing_for_a_business_statement_told_apart_by_its_first_day(home):
    """No id tells two of PayPal's business statements ending on one day
    apart, so its download adds the first day the second covers to its
    name. A preview offered to rename it to " (2)"."""
    business_statements(home)
    before = sorted(p.name for p in home.files().values())
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert sorted(p.name for p in home.files().values()) == before


@pytest.mark.parametrize("home", [PAYPAL], ids=["paypal"], indirect=True)
def test_a_pattern_change_keeps_a_business_statements_first_day(home):
    business_statements(home)
    home.set_pattern(ONE_NAME)
    said = home.rename("--apply")
    assert RENAMED_BOTH in said, said[-1500:]
    after = {body: p.name for body, p in home.files().items()}
    assert after == {body_of(FIRST_DAYS[0]): "%s Statement.pdf" % LAST_DAY,
                     body_of(FIRST_DAYS[1]): "%s Statement %s.pdf" % (LAST_DAY, FIRST_DAYS[1])}, (
        after, said[-1500:])
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert home.browser.asked == 0, "Rename reached for a browser"


@pytest.mark.parametrize("home", [PAYPAL], ids=["paypal"], indirect=True)
def test_a_preview_offers_nothing_for_an_old_business_statement_download_again_left(home):
    """Download again took the second business statement again, saved as
    "... 2026-08-15 (2).pdf", and no record names its old copy any more."""
    first, old = business_statements(home)
    app = home.build()
    doc = next(home.mod.Document.from_dict(r) for r in app.discovery.data.values()
               if home.mod.site.business_ref(r["href"]).start == FIRST_DAYS[1])
    new = downloaded(app, doc, body=AGAIN)
    saved(app)
    assert new.name == old.name[:-len(".pdf")] + " (2).pdf", new.name
    before = sorted(p.name for p in home.files().values())
    said = home.rename()
    assert NAMED_ALREADY in said, said[-1500:]
    assert sorted(p.name for p in home.files().values()) == before
