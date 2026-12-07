"""Every app's listing reaches the records it lists through the store.

The account map (account_documents_dirs, #201) names a folder for each
account. At the end of a listing read whole, the core says when an entry
names no account, most often one the site renamed. Since #280 an unscoped
listing compares the map with the accounts of the records its discovery
store found by get() or wrote by update() while the listing ran
(JsonStore.start_listing and finish_listing), so an account whose old
records are still in discovery.json is caught when the site lists it under
a new name.

That is right only while each app's listing reaches every row it lists
through get() or update(). A listing that read a record straight from
discovery.data, by key or by a test of whether the key is there, and
skipped a row it already knew, would leave that account out, and the core
would say a live account's folder names nothing listed. Someone told that
may take the folder away. So this reads the shape of each app's own
script. Its listing is cmd_discover and every method of the script and
function of the module it reaches. In it

* the store is asked for a listed row by get() at least once,
* discovery.data is only walked whole, counted, tested for anything at
  all, or has records taken away (a record taken away was not listed),
  never read or written by key, except where KNOWN says why,
* discovery.data handed to a function goes to one HELPERS names, each
  with what it does with the records, and
* the store an app lists into is the one it made in __init__, never
  swapped for another, since the notes live on the store.

What it cannot see. Whether a row the site lists is left out before the
store is asked, by a config that wants other kinds of document or by the
configured floor. Such an account's documents are never taken, and it had
no record before #280 either, so the map's check said the same of it then.

Measured 2026-12-07 across all 111 apps. Every listing asks get() of each
row it records (most as "if self.discovery.get(doc.key) is None"), and
the only read by key is Robinhood's of a record's old key while it moves it.
"""
import ast
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def entry_of(app: Path):
    for pattern in ("*_docs.py", "*_receipts.py"):
        found = sorted(app.glob(pattern))
        if found:
            return found[0]
    return None


APPS = sorted(d for d in (REPO / "apps").iterdir() if d.is_dir() and entry_of(d))

# Functions handed discovery.data in a listing, and what each does with it.
# None skips a row it lists or reads past get() for one.
HELPERS = {
    "len": "counts the records",
    "bool": "asks whether there are any",
    "set": "the keys, to compare with what was listed",
    "list": "the keys, to walk them",
    "sorted": "the keys in order",
    "_told_apart": "numbers rows that share their fields, each row then recorded through get()",
    "_stable_occurrences": "numbers rows that share their fields, each row then recorded "
                           "through get()",
    "_twins": "finds records that look alike, for the download's check",
    "clear_wrong_year_copies": "takes away copies filed under a wrong year",
    "adopt_account_keys": "E*TRADE moves records kept before #96 to their account's key",
    "relabel_by_statement": "E*TRADE moves a record to the account its saved PDF shows",
    "forget_superseded": "E*TRADE takes away unfinished records under keys of no account",
    "fold_keys_by_ids": "E*TRADE folds records 0.56.0 kept under the list's ids",
    "adopt_old_layout": "Meijer moves records of its old layout to their new keys",
    "hold_known_forms": "Optum tells which form of one title keeps its key",
    "drop_future_records": "State Farm takes away records dated in the future",
    "_workplace_occurrences": "Vanguard numbers workplace statements by period, each row then "
                              "recorded through get()",
    "drop_unaccounted": "Wells Fargo takes away records of no account that an account's own "
                        "record lists now",
}

# A read of discovery.data by key in a listing, by app and function, and why
# it leaves no listed row out.
KNOWN = {
    ("robinhood", "_adopt_legacy"): "reads the record under a statement's old key to take it "
                                    "away, and the statement is then written under its new "
                                    "key through update()",
}

WALKS = {"values", "items", "keys", "pop"}


def _is_store(node) -> bool:
    if isinstance(node, ast.Attribute) and node.attr == "discovery":
        return True
    return isinstance(node, ast.Name) and node.id == "discovery"


def _is_data(node) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "data" and _is_store(node.value)


def _callee(call: ast.Call) -> str:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        return f.attr
    return ""


def _script(app: Path):
    tree = ast.parse(entry_of(app).read_text(encoding="utf-8"))
    methods, functions = {}, {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
        for m in cls.body:
            if isinstance(m, ast.FunctionDef):
                methods.setdefault(m.name, m)
    return tree, methods, functions


def listing_path(app: Path):
    """The functions of the script cmd_discover reaches, by name."""
    _, methods, functions = _script(app)
    reached, todo = {}, ["cmd_discover"]
    while todo:
        name = todo.pop()
        fn = methods.get(name) or functions.get(name)
        if fn is None or name in reached:
            continue
        reached[name] = fn
        for node in ast.walk(fn):
            if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id == "self" and node.attr in methods):
                todo.append(node.attr)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in functions:
                todo.append(node.func.id)
            if isinstance(node, ast.Name) and node.id in functions:
                todo.append(node.id)
    return reached


def _parents(fn):
    up = {}
    for node in ast.walk(fn):
        for child in ast.iter_child_nodes(node):
            up[child] = node
    return up


def _use(node, up) -> str:
    """'' when this use of discovery.data leaves no listed row out, else
    what it does."""
    here, parent = node, up.get(node)
    while isinstance(parent, (ast.BoolOp, ast.UnaryOp)):
        here, parent = parent, up.get(parent)
    if parent is None:
        return "an unknown use"
    if isinstance(parent, ast.Attribute):
        return "" if parent.attr in WALKS else "reads it by .%s" % parent.attr
    if isinstance(parent, (ast.For, ast.comprehension)) and parent.iter is here:
        return ""
    if isinstance(parent, (ast.If, ast.IfExp, ast.While, ast.Assert)) and parent.test is here:
        return ""
    if isinstance(parent, ast.Subscript) and parent.value is here:
        return "" if isinstance(parent.ctx, ast.Del) else "reads or writes it by key"
    if isinstance(parent, ast.Call) and parent.func is not here:
        name = _callee(parent)
        return "" if name in HELPERS else "hands it to %s, which HELPERS does not name" % (name or "a call")
    if isinstance(parent, (ast.Compare, ast.Return, ast.Assign, ast.keyword)):
        if isinstance(parent, ast.keyword) and _callee(up.get(parent)) in HELPERS:
            return ""
        return "uses it in a %s" % type(parent).__name__
    return "uses it in a %s" % type(parent).__name__


def test_the_census_covers_every_app():
    """Not a census of nothing."""
    assert len(APPS) > 100
    assert all(listing_path(app) for app in APPS)


@pytest.mark.parametrize("app", APPS, ids=lambda p: p.name)
def test_the_listing_asks_the_store_for_the_rows_it_lists(app):
    asked = [node for fn in listing_path(app).values() for node in ast.walk(fn)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and node.func.attr == "get" and _is_store(node.func.value)]
    assert asked, "%s's listing never asks its discovery store for a row by get()" % app.name


@pytest.mark.parametrize("app", APPS, ids=lambda p: p.name)
def test_the_listing_reads_no_record_past_the_store(app):
    wrong = []
    for name, fn in listing_path(app).items():
        up = _parents(fn)
        for node in ast.walk(fn):
            if not _is_data(node):
                continue
            what = _use(node, up)
            if what and (app.name, name) not in KNOWN:
                wrong.append("%s line %d %s" % (name, node.lineno, what))
    assert not wrong, ("%s's listing reaches discovery.data past get() and update(), so the "
                       "account map's check could miss an account it lists. %s"
                       % (app.name, "; ".join(wrong)))


@pytest.mark.parametrize("app", APPS, ids=lambda p: p.name)
def test_the_store_listed_into_is_the_one_made_at_the_start(app):
    tree, _, _ = _script(app)
    swapped = []
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name != "__init__"):
        for node in ast.walk(fn):
            targets = node.targets if isinstance(node, ast.Assign) else (
                [node.target] if isinstance(node, (ast.AnnAssign, ast.AugAssign)) else [])
            for t in targets:
                if isinstance(t, ast.Attribute) and t.attr in ("discovery", "data") and (
                        t.attr == "discovery" or _is_store(t.value)):
                    swapped.append("%s line %d" % (fn.name, node.lineno))
    assert not swapped, "%s sets its discovery store or its records anew: %s" % (
        app.name, ", ".join(swapped))


# Settings of accounts an app reads from its config.json, and what each does.
# One that leaves accounts out of a listing belongs in the core's
# listing.ACCOUNT_SETTINGS, so the map's check compares with every record
# when it is set. One that names or relabels an account changes what the
# Account column says, which is what the map is written in.
NAMING_SETTINGS = {
    "account_labels": "relabels an account, and the label is its Account column",
    "account_name": "names the one account of an Amex banking sign-in",
}

_SETTING = re.compile(r"""(?:config|cfg)\w*\s*(?:\.get\(\s*|\[\s*)["']([a-z0-9_]*account[a-z0-9_]*)["']""")


def test_every_setting_of_accounts_is_known_to_the_check():
    from paperpull_core import listing
    read = {}
    for app in APPS:
        for f in app.glob("*.py"):
            for key in _SETTING.findall(f.read_text(encoding="utf-8")):
                read.setdefault(key, set()).add(app.name)
    unknown = {k: sorted(v) for k, v in read.items()
               if k not in listing.ACCOUNT_SETTINGS and k not in NAMING_SETTINGS}
    assert not unknown, ("a setting of accounts the map's check does not know. One that "
                         "leaves accounts out of a listing goes in listing.ACCOUNT_SETTINGS, "
                         "one that names them in NAMING_SETTINGS: %s" % unknown)
    assert "only_accounts" in read, "the census of settings finds nothing"


def test_every_known_read_is_still_there():
    """A KNOWN entry whose read has gone says nothing, so it goes too."""
    for (app, name) in KNOWN:
        fn = listing_path(REPO / "apps" / app).get(name)
        assert fn is not None, (app, name)
        up = _parents(fn)
        assert any(_is_data(n) and _use(n, up) for n in ast.walk(fn)), (app, name)


# The census at work, on scripts written for it.

def _judge(source: str, tmp_path: Path):
    app = tmp_path / "fake"
    app.mkdir()
    (app / "fake_docs.py").write_text(source, encoding="utf-8")
    wrong = []
    for name, fn in listing_path(app).items():
        up = _parents(fn)
        wrong += [_use(n, up) for n in ast.walk(fn) if _is_data(n) and _use(n, up)]
    return wrong


SKIPS_A_KNOWN_ROW = '''
class App:
    def cmd_discover(self):
        for doc in rows():
            if doc.key in self.discovery.data:
                continue
            self.discovery.update(doc.key, doc.to_dict())
'''

READS_BY_KEY = '''
class App:
    def cmd_discover(self):
        self._record(rows())

    def _record(self, docs):
        for doc in docs:
            if self.discovery.data.get(doc.key) is None:
                self.discovery.update(doc.key, doc.to_dict())
'''

WRITES_BY_KEY = '''
class App:
    def cmd_discover(self):
        for doc in rows():
            self.discovery.data[doc.key] = doc.to_dict()
'''

HANDS_TO_A_STRANGER = '''
class App:
    def cmd_discover(self):
        for doc in only_new(rows(), self.discovery.data):
            self.discovery.update(doc.key, doc.to_dict())
'''

AS_EVERY_APP_DOES = '''
class App:
    def cmd_discover(self):
        for doc in rows():
            if self.discovery.get(doc.key) is None:
                self.discovery.update(doc.key, doc.to_dict())
        gone = [k for k, r in (self.discovery.data or {}).items() if r.get("x")]
        for key in gone:
            del self.discovery.data[key]
        print(len(self.discovery.data), [d for d in self.discovery.data.values()])
        if not self.discovery.data:
            return
'''


@pytest.mark.parametrize("source", [SKIPS_A_KNOWN_ROW, READS_BY_KEY, WRITES_BY_KEY,
                                    HANDS_TO_A_STRANGER])
def test_a_listing_that_reads_past_the_store_is_found(source, tmp_path):
    assert _judge(source, tmp_path)


def test_a_listing_that_reads_through_the_store_passes(tmp_path):
    assert _judge(AS_EVERY_APP_DOES, tmp_path) == []
