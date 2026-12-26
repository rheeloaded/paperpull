"""Parses each source text once a run, for the core's suites.

The censuses of core/tests read every app's source with ast, and nearly
every one parses the files for itself. On 2026-12-26 core-censuses-2 asked
for a whole file's tree 38,524 times, and only 1,496 of the texts were
different. The parsing took 369 of the suite's 891 s. So this keeps the
tree of each text and hands the same one to whoever asks for it again.

The same text always parses to the same tree, so no census can tell, so
long as none changes a tree it was given. One that did would change it for
every census after it, and could hide what they look for. So each tree is
taken down as it is made, every node and every attribute, and compared as
the run ends, and a run in which one changed fails and says which text it
was. A census that has to change a tree copies it first with copy.deepcopy,
as test_every_diagnose_lists_as_its_discover_does does.

Only a plain ast.parse(text) of a whole module is kept. A call with any
other mode or option, a source given as bytes and a text that does not
parse all go to Python as they came, so each error is raised afresh, with
the name it was given. A short text, a case written in a test, costs less
to parse than to keep.

pytest has trees of its own. It reads a test file as bytes to rewrite its
asserts, and to print where a test failed, an expected failure included, it
parses the file again and leaves a list of its own on the tree
(PYTESTS_OWN).

The runner loads it with -p one_tree_per_text. pytest run by hand in core/
does without it, and finds the same.
"""
import ast
import hashlib
import pickle

# Shorter texts are parsed each time. Every app's source is far longer.
WORTH_KEEPING = 2000
# The name pytest gives a test file it parses for a traceback
# (getstatementrange_ast in _pytest/_code/source.py).
PYTESTS_OWN = "source"

_parse = ast.parse
# Each text's tree, and what it was as it was made.
_kept = {}


def _taken_down(tree) -> bytes:
    return hashlib.sha256(pickle.dumps(tree, protocol=5)).digest()


def parse(source, filename="<unknown>", mode="exec", **options):
    """ast.parse, but one tree for one text."""
    if (mode != "exec" or options or filename == PYTESTS_OWN or type(source) is not str
            or len(source) < WORTH_KEEPING):
        return _parse(source, filename, mode, **options)
    if source not in _kept:
        tree = _parse(source, filename, mode)
        try:
            _kept[source] = tree, _taken_down(tree)
        except RecursionError:
            # Nested too deep to take down, so it could change unseen.
            return tree
    return _kept[source][0]


def changed() -> list:
    """The first line of each kept text whose tree is not as it was made."""
    return [source.strip().splitlines()[0] for source, (tree, made) in _kept.items()
            if _taken_down(tree) != made]


def pytest_configure(config):
    ast.parse = parse


def pytest_unconfigure(config):
    ast.parse = _parse
    _kept.clear()


def pytest_sessionfinish(session):
    bad = changed()
    if bad:
        session.exitstatus = 1
        print("\nA test changed a tree that every test of this run shares. Copy a tree "
              "with copy.deepcopy before changing it (tools/pytest_plugins/%s.py). "
              "The texts begin with these lines.\n  %s" % (__name__, "\n  ".join(bad)))
