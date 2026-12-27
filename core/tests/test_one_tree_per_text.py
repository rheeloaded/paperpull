"""The plugin that parses each source text once for the core's suites
(tools/pytest_plugins/one_tree_per_text.py).

A census reads the same tree another census read, so what has to hold is
that the tree is the one Python makes of the text, that everything the
plugin does not keep goes to Python as it came, and that a run in which a
test changed a shared tree fails rather than let the next census read it.
The suites here are made up, and each runs in a pytest of its own through
the runner, as the core's do.
"""
import ast
import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import run_all_tests as rat

# Long enough to be kept, and a fresh text each time it is asked for.
LONG = "import os\n\ndef first(a, b=1):\n    return os.path.join(a, 'x' * b)\n" + "# filler\n" * 400


@pytest.fixture
def plugin():
    spec = importlib.util.spec_from_file_location("one_tree_per_text_under_test",
                                                  rat.PLUGINS / (rat.ONE_TREE + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Python's own, whether or not this run has the plugin loaded itself.
    module._parse = lambda source, *a, **k: compile(
        source, k.pop("filename", a[0] if a else "<unknown>"), k.pop("mode", a[1] if len(a) > 1 else "exec"),
        ast.PyCF_ONLY_AST | (ast.PyCF_TYPE_COMMENTS if k.pop("type_comments", False) else 0), **k)
    return module


def _dump(tree):
    return ast.dump(tree, include_attributes=True)


def test_one_text_has_one_tree_and_it_is_the_one_python_makes(plugin):
    first = plugin.parse(LONG)
    again = plugin.parse("".join(list(LONG)), filename="another.py")
    assert again is first
    assert _dump(first) == _dump(compile(LONG, "x", "exec", ast.PyCF_ONLY_AST))
    other = plugin.parse(LONG + "x = 1\n")
    assert other is not first and _dump(other) != _dump(first)
    assert plugin.changed() == []


@pytest.mark.parametrize("ask", [
    lambda p: p.parse(LONG.encode("utf-8")),
    lambda p: p.parse(LONG, type_comments=True),
    lambda p: p.parse("(" + LONG.count("f") * "1 + " + "1)" + " " * 3000, mode="eval"),
    lambda p: p.parse("x = 1\n"),
    lambda p: p.parse(LONG, "source", "exec"),
], ids=["bytes", "an option", "another mode", "a short text", "pytest's own"])
def test_anything_but_a_whole_module_of_text_is_parsed_each_time(plugin, ask):
    first, again = ask(plugin), ask(plugin)
    assert first is not again and _dump(first) == _dump(again)
    assert not plugin._kept


def test_a_text_that_does_not_parse_raises_each_time_with_its_own_name(plugin):
    for name in ("one.py", "two.py"):
        with pytest.raises(SyntaxError) as raised:
            plugin.parse(LONG + "def (\n", filename=name)
        assert raised.value.filename == name


CHANGES = {
    "a node replaced": "tree.body[1].name = 'second'",
    "a node taken out of a list": "del tree.body[0]",
    "a mark of the census's own": "tree.body[1].parent = tree",
    "a line number": "ast.increment_lineno(tree)",
}


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_changed_tree_is_named(plugin, change):
    exec(change, {"tree": plugin.parse(LONG), "ast": ast})
    assert plugin.changed() == ["import os"]


SUITE = """import ast, copy
LONG = %r

def test_reads():
    tree = %s
    tree.body[1].name = 'second'

def test_reads_it_again():
    assert ast.parse(LONG) is ast.parse(LONG)
"""


def _run(tmp_path, tree, head="", **part):
    (tmp_path / "pytest.ini").write_text((REPO / "pytest.ini").read_text(encoding="utf-8"),
                                         encoding="utf-8")
    tests = tmp_path / "core" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_every_made_up_census.py").write_text(head + SUITE % (LONG, tree), encoding="utf-8")
    output, code, _records = rat.run_suite(tmp_path / "core", Path(sys.executable), timeout=300, **part)
    return output, code


def test_a_core_suite_whose_test_changed_a_shared_tree_fails(tmp_path):
    """Every test of it passes, and the run fails and says why."""
    output, code = _run(tmp_path, "ast.parse(LONG)", part="core-censuses-2")
    assert "2 passed" in output and "failed" not in output, output
    assert code == 1 and "A test changed a tree" in output and "import os" in output, output


def test_a_core_suite_whose_test_changed_a_copy_passes(tmp_path):
    output, code = _run(tmp_path, "copy.deepcopy(ast.parse(LONG))", part="core-censuses-2")
    assert code == 0 and "2 passed" in output and "changed a tree" not in output, output


def test_a_failure_pytest_prints_is_not_taken_for_a_changed_tree(tmp_path):
    """pytest parses a failing test's file to print it, and leaves a list of
    its own on that tree. A census that reads the test files had parsed the
    same text, so the run was said to have changed it, an expected failure's
    too, and the first half of the censuses has three of those."""
    output, code = _run(tmp_path, "copy.deepcopy(ast.parse(open(__file__, encoding='utf-8').read()))\n"
                        "    pytest.xfail('as expected')", part="core-censuses-2", head="import pytest\n")
    assert code == 0 and "1 passed, 1 xfailed" in output and "changed a tree" not in output, output


def test_only_the_cores_suites_share_their_trees(tmp_path):
    """Any other suite parses as it always has."""
    output, code = _run(tmp_path, "ast.parse(LONG)")
    assert code == 1 and "1 failed, 1 passed" in output, output
    assert "changed a tree" not in output, output
