"""Every Diagnose counts what it read under a key the core reads.

The core reads a Diagnose's finding, the dict an app writes through
write_shaped with "signed_out" in it, for whether it read anything
(paperpull_core.words, _note_what_was_read). A finding whose app's own
checks said it was signed out or met a security check, and that read
nothing, ends as a report that read nothing, and the person is told to sign
in and make it again.

The core read only "collected". Most apps keep what the provider's own list
gave another way. Four count it as "documents_total", U.S. Bank its own
reader's count as "statements_read", Discover Card its statement links as
"statement_links", and 36 apps built from one template keep the documents
their run's own reader recognized as a list, "documents_recognized" or
"bills_recognized". A report of theirs that read the list where a check also
tripped told the person to sign in, when it held what a repair needs. The
core reads words.COUNT_KEYS and words.LIST_KEYS now.

It does not read "rows_collected", "links_collected" or "collected_generic",
a Diagnose's own reading of every row or link on the page, in most apps a
loose scrape, which a sign-in page's own lists of links fill. Read as rows
read, a report made signed out would say it was saved. T-Mobile's
"collected" was such a scrape, and it writes it as "rows_collected" now.
test_every_count_the_core_reads_finds_nothing_on_a_sign_in_page.py runs
each reader the core reads the work of against made-up sign-in pages.

- Every count written into a finding, a len(), a sum() or a whole number,
  goes under a key the core reads, one it reads past or one named here as a
  count of something other than documents. A new name fails until it is
  put in one of them.
- Every finding counts under a key the core reads or keeps a list there, or
  its app is named here as one whose Diagnose counts only what the core
  does not read, or as one that counts no documents at the top of its
  finding. Both lists are exact, so a name that no longer belongs fails too.
- Every list under a key of LIST_KEYS is built in place, a list or a
  comprehension, never an error or a dict, or the app is named.
- Every key a Diagnose reads back from its finding is one it writes. U.S.
  Bank printed "Rows collected" from a key it never wrote, so the line read
  "Rows collected: ?", and its year picker line read another such key.

That each write of a key of COUNT_KEYS is a count, never an error, is held
by test_diagnose_counts_what_it_collected.py.

A finding is found by what it does. In each function of an app's own
script, a name passed to write_shaped as what to write is a finding when
the function writes "signed_out" into it. A key is read when it is written
as a subscript, plain, added to or typed, or in a dict literal the name is
given, or through update(), setdefault() or dict(). A key held in a
variable is not read, and no app writes one that way.
"""
import ast
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "core"))

from paperpull_core.words import COUNT_KEYS, LIST_KEYS  # noqa: E402

ENTRIES = sorted(p for p in REPO.glob("apps/*/*.py")
                 if p.name.endswith(("_docs.py", "_receipts.py")) and not p.name.startswith("."))

# Counts the core reads past, a Diagnose's own reading of the page.
NOT_READ = {
    "rows_collected": "every row a page has that holds a link, a date or a word in most apps, "
                      "a sign-in page's lists of links among them",
    "links_collected": "every link on the tab, a sign-in page's among them",
    "collected_generic": "every row holding a date, a sign-in page's dated notices among them",
}

# Counts a finding holds that are not of documents read, so the core does
# not read them as something read.
NOT_DOCUMENTS = {
    "print_receipt_controls": "the Print receipt controls on one receipt page",
    "invoice_controls": "the invoice controls on one receipt page",
    "pay_assignments": "Paylocity's pay assignments, the jobs a person is paid for",
}

# The apps whose Diagnose counts only what the core reads past, so a check
# that tripped there still reads as nothing read.
UNREAD_ONLY = {
    "atruvia": "counts only visible document headers; Diagnose does not call the document API",
    "tmobile": "counts a loose scrape of every table row, [role=row] or li holding a link",
    "treasurydirect": "counts every link on the tab",
    "applecard": "keeps what each section's reader recognized as a dict of counts by kind",
}

# The apps whose Diagnose finding counts no documents at its top, so a check
# that tripped there still reads as nothing read.
COUNTS_NO_DOCUMENTS = {
    "amazon": "counts the controls on one receipt page",
    "bestbuy": "counts the controls on one receipt page",
    "ebay": "counts the controls on one receipt page",
    "gap": "counts the controls on one receipt page",
    "homedepot": "counts the controls on one receipt page",
    "lowes": "counts the controls on one receipt page",
    "target": "counts the controls on one receipt page",
    "walmart": "counts the controls on one receipt page",
    "costco": "counts its history rows inside its history survey",
    "github": "counts its history rows inside its history survey",
    "kroger": "counts its history rows inside its history survey",
    "meijer": "counts its history rows inside its history survey",
    "apple": "says whether each of its two stores was signed in",
    "uber": "says whether rides and Uber Eats were each signed in",
    "bofa": "surveys the page and counts nothing",
}

# The apps whose finding holds something other than a list built in place
# under a key of LIST_KEYS, which the core then reads past.
NOT_A_LIST = {
    "applecard": "a dict of counts by kind",
}


def _const_key(key):
    """A constant key, through Fixed("...") as ING writes its keys, or None."""
    if isinstance(key, ast.Call) and key.args and isinstance(key.args[0], ast.Constant):
        key = key.args[0]
    return key.value if isinstance(key, ast.Constant) and isinstance(key.value, str) else None


def _is_name(node, name) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _is_count(node) -> bool:
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in ("len", "sum")):
        return True
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return True
    if isinstance(node, ast.IfExp):
        return _is_count(node.body) or _is_count(node.orelse)
    return False


def _dict_items(node):
    """The constant keys of a dict literal, dict(...) or a list of pairs."""
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            key = _const_key(k) if k is not None else None
            if key:
                yield key, v
    elif isinstance(node, (ast.List, ast.Tuple)):
        for pair in node.elts:
            if isinstance(pair, (ast.Tuple, ast.List)) and len(pair.elts) == 2:
                key = _const_key(pair.elts[0])
                if key:
                    yield key, pair.elts[1]
    elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
          and node.func.id == "dict"):
        for kw in node.keywords:
            if kw.arg:
                yield kw.arg, kw.value
        for arg in node.args:
            yield from _dict_items(arg)


def _targets(node):
    if isinstance(node, (ast.Tuple, ast.List)):
        for part in node.elts:
            yield from _targets(part)
    else:
        yield node


def _writes(func, name):
    """Each key written into `name` in this function, with its value."""
    for node in ast.walk(func):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if _is_name(target, name):
                    yield from _dict_items(node.value)
                for part in _targets(target):
                    if isinstance(part, ast.Subscript) and _is_name(part.value, name):
                        key = _const_key(part.slice)
                        if key:
                            value = node.value
                            if (isinstance(target, (ast.Tuple, ast.List))
                                    and isinstance(value, (ast.Tuple, ast.List))
                                    and len(value.elts) == len(target.elts)
                                    and part in target.elts):
                                value = value.elts[target.elts.index(part)]
                            yield key, value
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            target = node.target
            if isinstance(target, ast.Subscript) and _is_name(target.value, name):
                key = _const_key(target.slice)
                if key and node.value is not None:
                    yield key, node.value
            elif _is_name(target, name) and node.value is not None:
                yield from _dict_items(node.value)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and _is_name(node.func.value, name)):
            if node.func.attr == "update":
                for kw in node.keywords:
                    if kw.arg:
                        yield kw.arg, kw.value
                for arg in node.args:
                    yield from _dict_items(arg)
            elif node.func.attr in ("setdefault", "__setitem__") and len(node.args) == 2:
                key = _const_key(node.args[0])
                if key:
                    yield key, node.args[1]


def _reads(func, name):
    """Each key this function reads back from `name`, with its line."""
    for node in ast.walk(func):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get" and _is_name(node.func.value, name) and node.args):
            key = _const_key(node.args[0])
            if key:
                yield key, node.lineno
        elif (isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load)
              and _is_name(node.value, name)):
            key = _const_key(node.slice)
            if key:
                yield key, node.lineno
        elif (isinstance(node, ast.Compare) and len(node.ops) == 1
              and isinstance(node.ops[0], (ast.In, ast.NotIn))
              and _is_name(node.comparators[0], name)):
            key = _const_key(node.left)
            if key:
                yield key, node.lineno


def _shaped_names(func):
    for node in ast.walk(func):
        if not isinstance(node, ast.Call) or len(node.args) < 2:
            continue
        called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if called != "write_shaped":
            continue
        report = node.args[1]
        if (isinstance(report, ast.Call) and _is_name(report.func, "_fixed_fields")
                and not report.args and len(report.keywords) == 1 and report.keywords[0].arg is None):
            report = report.keywords[0].value
        if isinstance(report, ast.Name):
            yield report.id


def findings_in(tree):
    """Each Diagnose finding in a module, as (function, name, writes, reads)."""
    for func in ast.walk(tree):
        if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for name in sorted(set(_shaped_names(func))):
            writes = list(_writes(func, name))
            if any(key == "signed_out" for key, _ in writes):
                yield func, name, writes, list(_reads(func, name))


def _findings(path: Path):
    return list(findings_in(ast.parse(path.read_text(encoding="utf-8"))))


def _app(path: Path) -> str:
    return path.parent.name


def _unknown_counts(findings):
    return sorted({key for _f, _n, writes, _r in findings for key, value in writes
                   if _is_count(value) and key not in COUNT_KEYS and key not in NOT_READ
                   and key not in NOT_DOCUMENTS})


def _is_list(node) -> bool:
    return isinstance(node, (ast.List, ast.ListComp))


def _reads_something(findings) -> bool:
    """Whether every finding writes a count the core reads, or a list built
    in place under a key of LIST_KEYS."""
    return all(any(key in COUNT_KEYS or (key in LIST_KEYS and _is_list(value))
                   for key, value in writes)
               for _f, _n, writes, _r in findings)


def _counts_unread(findings) -> bool:
    return all(any(key in NOT_READ or key in LIST_KEYS for key, _ in writes)
               for _f, _n, writes, _r in findings)


def _not_lists(findings):
    return ["%s at line %d" % (key, value.lineno) for _f, _n, writes, _r in findings
            for key, value in writes if key in LIST_KEYS and not _is_list(value)]


def _read_unwritten(findings):
    out = []
    for _func, _name, writes, reads in findings:
        written = {key for key, _ in writes}
        out += ["%s at line %d" % (key, line) for key, line in reads if key not in written]
    return out


def test_the_census_reads_every_diagnose():
    """Every app script that writes signed_out has its finding read here,
    so a finding built some way this does not follow fails rather than
    passing unread."""
    found = {path: _findings(path) for path in ENTRIES}
    assert sum(len(f) for f in found.values()) >= 90, "the census found the findings"
    unread = [str(path.relative_to(REPO)) for path, f in found.items()
              if not f and '"signed_out"' in path.read_text(encoding="utf-8")]
    assert not unread, "these write signed_out in a finding this census did not find: %s" % unread


@pytest.mark.parametrize("path", ENTRIES, ids=_app)
def test_every_count_is_one_the_core_reads_or_is_not_of_documents(path):
    unknown = _unknown_counts(_findings(path))
    assert not unknown, (
        "%s counts under %s, which the core does not read for whether a Diagnose read "
        "anything. Count what a reader of the provider's list read under a key of "
        "paperpull_core.words.COUNT_KEYS, the page's own rows under rows_collected, or name a "
        "count of something other than documents in NOT_DOCUMENTS here."
        % (path.relative_to(REPO), ", ".join(unknown)))


@pytest.mark.parametrize("path", ENTRIES, ids=_app)
def test_every_diagnose_counts_its_documents_where_the_core_reads(path):
    findings = _findings(path)
    if not findings:
        return
    app = _app(path)
    reads, unread = _reads_something(findings), _counts_unread(findings)
    if app in UNREAD_ONLY:
        assert unread and not reads, (
            "%s is named in UNREAD_ONLY, as counting only what the core reads past, and it %s, "
            "so take it off" % (app, "counts where the core reads" if reads else "counts nothing"))
    elif app in COUNTS_NO_DOCUMENTS:
        assert not reads and not unread, ("%s now counts something, so take it off "
                                          "COUNTS_NO_DOCUMENTS" % app)
    else:
        assert reads, (
            "%s's Diagnose counts nothing the core reads, under paperpull_core.words.COUNT_KEYS "
            "or as a list under LIST_KEYS, so a report that read the list where a sign-in check "
            "tripped tells the person to sign in. Count what its run's own reader read under "
            "collected. If all it counts is the page's own rows, name the app in UNREAD_ONLY."
            % path.relative_to(REPO))


@pytest.mark.parametrize("path", ENTRIES, ids=_app)
def test_a_list_the_core_reads_is_a_list(path):
    wrong = _not_lists(_findings(path))
    app = _app(path)
    if app in NOT_A_LIST:
        assert wrong, "%s now writes a list, so take it off NOT_A_LIST" % app
    else:
        assert not wrong, ("%s writes something other than a list built in place under a key "
                           "the core reads as a list of documents recognized: %s"
                           % (path.relative_to(REPO), ", ".join(wrong)))


def test_every_app_named_here_is_an_app_with_a_finding():
    apps = {_app(path) for path in ENTRIES if _findings(path)}
    named = set(COUNTS_NO_DOCUMENTS) | set(UNREAD_ONLY) | set(NOT_A_LIST)
    assert named <= apps, named - apps
    assert not set(COUNTS_NO_DOCUMENTS) & set(UNREAD_ONLY)


@pytest.mark.parametrize("path", ENTRIES, ids=_app)
def test_what_diagnose_reads_back_it_wrote(path):
    unwritten = _read_unwritten(_findings(path))
    assert not unwritten, ("%s reads back from its finding what it never writes there, so "
                           "what it prints of it is never right: %s"
                           % (path.relative_to(REPO), ", ".join(unwritten)))


def test_the_core_reads_no_key_named_here_as_not_read():
    named = set(NOT_DOCUMENTS) | set(NOT_READ)
    assert not named & (set(COUNT_KEYS) | set(LIST_KEYS))


def test_every_key_named_here_is_written_by_an_app():
    """A key no app writes any more is taken off, so the lists only say
    what is so."""
    written = {key for path in ENTRIES for _f, _n, writes, _r in _findings(path) for key, _ in writes}
    stale = (set(COUNT_KEYS) | set(LIST_KEYS) | set(NOT_READ) | set(NOT_DOCUMENTS)) - written
    assert not stale, stale


# The census's own checks, against invented code.

def _one(src):
    return list(findings_in(ast.parse(src)))


FINDING = '''
def cmd_diagnose(self):
    info = {"timestamp": now_iso()}
    info["signed_out"] = site.looks_signed_out(page)
    %s
    write_shaped(out, info, words)
    %s
'''


def test_a_count_under_a_new_key_is_found():
    findings = _one(FINDING % ('info["statements_found"] = len(rows)', ""))
    assert _unknown_counts(findings) == ["statements_found"]
    assert not _reads_something(findings)


@pytest.mark.parametrize("write", [
    'info["documents_total"] = len(rows)',
    'info[Fixed("documents_total")] = len(rows)',
    'info["documents_total"]: int = len(rows)',
    'info.update(documents_total=len(rows))',
    'info.update({"documents_total": len(rows)})',
    'info.update([("documents_total", len(rows))])',
    'info.setdefault("documents_total", len(rows))',
    'info["documents_total"], info["more"] = len(rows), bool(more)',
])
def test_a_count_the_core_reads_is_found_however_it_is_written(write):
    findings = _one(FINDING % (write, ""))
    assert _reads_something(findings), write
    assert not _unknown_counts(findings), write


def test_a_finding_written_whole_is_read():
    src = '''
def cmd_diagnose(self):
    info = {"signed_out": site.looks_signed_out(page), "documents_total": len(docs)}
    write_shaped(out, info, words)
'''
    for report in (src, src.replace("out, info,", "out, _fixed_fields(**info),")):
        findings = _one(report)
        assert findings and _reads_something(findings)


def test_a_finding_that_counts_nothing_is_found():
    findings = _one(FINDING % ('info["rows"] = rows', ""))
    assert findings and not _reads_something(findings)


@pytest.mark.parametrize("write", [
    'info["documents_recognized"] = [{"date": d.date_text} for d in found_docs[:40]]',
    'info["bills_recognized"] = [{"date": b.date_text} for b in bills]',
    'info["documents_recognized"] = []',
])
def test_a_list_the_core_reads_is_found(write):
    findings = _one(FINDING % (write, ""))
    assert _reads_something(findings) and not _not_lists(findings), write


@pytest.mark.parametrize("write", [
    'info["documents_recognized"] = _recognized(found_docs)',
    'info["documents_recognized"] = "ERR %s" % e',
    'info["documents_recognized"] = len(found_docs)',
])
def test_something_other_than_a_list_under_a_list_key_is_found(write):
    findings = _one(FINDING % (write, ""))
    assert _not_lists(findings) and not _reads_something(findings), write


def test_a_scrape_the_core_reads_past_is_no_count_it_reads():
    findings = _one(FINDING % ('info["rows_collected"] = len(docs)', ""))
    assert not _reads_something(findings) and _counts_unread(findings)
    assert not _unknown_counts(findings)


def test_a_file_without_signed_out_is_no_finding():
    src = '''
def cmd_trace(self):
    info = {"rows": len(rows)}
    write_shaped(out, info, words)
'''
    assert not _one(src)


@pytest.mark.parametrize("read", [
    'print(info.get("collected", "?"))',
    'print(info["collected"])',
    'if "collected" in info: print(1)',
])
def test_a_key_read_back_but_never_written_is_found(read):
    findings = _one(FINDING % ('info["collected_generic"] = len(docs)', read))
    assert _read_unwritten(findings) and _read_unwritten(findings)[0].startswith("collected ")


def test_a_key_read_back_as_written_passes():
    findings = _one(FINDING % ('info["collected_generic"] = len(docs)',
                               'print(info.get("collected_generic", "?"))'))
    assert not _read_unwritten(findings)
