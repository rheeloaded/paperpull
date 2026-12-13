"""Every step and reason an app writes into a failure file is kept.

failure._step keeps a step or reason only when it is lowercase words and
spaces, because a capital or a punctuation mark is how the app's own words
are told from a page's. That guard is deliberate. What it cost was that
several apps wrote a fixed reason with a capital or an apostrophe, and the
failure file a tester sent said "unnamed step", so nobody could tell what
had stopped (#284 PayPal, #305 Strike).

This reads every app's source for each write_failure call and checks that
each fixed step and reason survives _step unchanged, and that every answer
Strike's csv_problem can give does too, since that one is passed on as a
reason from a variable.
"""
import ast
import csv
import io
import json
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paperpull_core import failure  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APPS = ROOT / "apps"


def _assigned(name, scope, before):
    """Every value a name is given inside the function around a call, above
    the call, since a later assignment cannot have been what it passed."""
    out = []
    for node in ast.walk(scope):
        if isinstance(node, ast.Assign) and node.lineno < before:
            if any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
                out.append(node.value)
    return out


def _strings(node, scope, before, seen=()):
    """The fixed strings an argument can hold, followed through a name, a
    conditional and a concatenation. A value built from anything else is
    not a fixed string and is left to the app's own tests."""
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.IfExp):
        return _strings(node.body, scope, before, seen) + _strings(node.orelse, scope, before, seen)
    if isinstance(node, ast.BoolOp):
        return [s for v in node.values for s in _strings(v, scope, before, seen)]
    if isinstance(node, ast.Name) and node.id not in seen and scope is not None:
        return [s for v in _assigned(node.id, scope, before)
                for s in _strings(v, scope, before, seen + (node.id,))]
    return []


# Helpers that hand their reason on to write_failure, and where it sits.
FEEDERS = {"_refuse_page": (1, "why"), "_to_review": (4, "reason")}


def _provider(path):
    """The provider name an app hands write_failure, from its own source."""
    for sibling in sorted(path.parent.glob("*.py")):
        found = re.search(r"provider\s*=\s*['\"]([^'\"]+)['\"]",
                          sibling.read_text(encoding="utf-8"))
        if found:
            return found.group(1)
    return path.parent.name


def _calls():
    for path in sorted(APPS.glob("*/*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        scopes = {}
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for node in ast.walk(fn):
                    scopes[id(node)] = fn
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in FEEDERS:
                pos, kw = FEEDERS[name]
                given = {"reason": node.args[pos]} if len(node.args) > pos else {}
                given.update({"reason": k.value for k in node.keywords if k.arg == kw})
                for label, value in given.items():
                    for text in _strings(value, scopes.get(id(node)), node.lineno):
                        yield ("%s:%d" % (path.relative_to(ROOT), node.lineno), label, text,
                           _provider(path))
                continue
            if name != "write_failure":
                continue
            # self.write_failure(step, reason) and failure.write_failure(
            # dir, command, step, reason) take them in different places.
            skip = 2 if (isinstance(f, ast.Attribute)
                         and getattr(f.value, "id", "") == "failure") else 0
            given = {}
            for i, label in enumerate(("step", "reason")):
                if len(node.args) > skip + i:
                    given[label] = node.args[skip + i]
            for kw in node.keywords:
                if kw.arg in ("step", "reason"):
                    given[kw.arg] = kw.value
            for label, value in given.items():
                for text in _strings(value, scopes.get(id(node)), node.lineno):
                    yield ("%s:%d" % (path.relative_to(ROOT), node.lineno), label, text,
                       _provider(path))


def _written(provider, label, text, folder):
    """What a failure file says for this step or reason, as written."""
    args = {"step": "check the page", "reason": ""}
    args[label] = text
    path = failure.write_failure(folder, "run", provider=provider,
                                 say=lambda *a, **k: None, **args)
    assert path, "no file was written"
    return json.loads(Path(path).read_text(encoding="utf-8"))[label]


def test_every_literal_step_and_reason_is_written_as_it_is():
    seen, lost, done = 0, [], {}
    with tempfile.TemporaryDirectory() as folder:
        for where, label, text, provider in _calls():
            seen += 1
            key = (provider, label, text)
            if key not in done:
                done[key] = _written(provider, label, text, folder)
            if done[key] != text:
                lost.append("%s %s %r is written as %r" % (where, label, text, done[key]))
    assert seen > 1000, "the census found only %d strings" % seen
    assert not lost, "these are not kept in a failure file:\n" + "\n".join(lost)


def test_every_literal_step_and_reason_survives_the_step_check():
    lost = ["%s %s %r" % (where, label, text) for where, label, text, _ in _calls()
            if failure._step(text) != text]
    assert not lost, "these would be written as unnamed step:\n" + "\n".join(lost)


def _strike():
    sys.path.insert(0, str(APPS / "strike"))
    try:
        import strike_site
    finally:
        sys.path.remove(str(APPS / "strike"))
    return strike_site


def _csv(rows):
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue().encode()


def test_every_answer_of_the_strike_csv_check_is_kept():
    site = _strike()
    header = list(site.CSV_COLUMNS)
    when = header.index("Date & Time (UTC)")

    def row(date):
        r = [""] * len(header)
        r[when] = date
        return r

    cases = [
        b"\xff\xfe\x00",
        b"",
        _csv([["nothing", "like", "it"]]),
        _csv([header, row("Jan 05 2025 10:00:00")[:-1]]),
        _csv([header, row("5th of January")]),
        _csv([header, row("Mar 05 2025 10:00:00")]),
        _csv([header]),
    ]
    answers = {site.csv_problem(c, 2025, 1) for c in cases}
    answers.add(site.csv_problem(_csv([header, row("Mar 05 2025 10:00:00")]), 2025, None))
    answers.add(site.csv_problem(_csv([header, row("Mar 05 2024 10:00:00")]), 2025, None))
    answers.discard("")
    assert len(answers) >= 6, answers
    with tempfile.TemporaryDirectory() as folder:
        for answer in answers:
            assert failure._step(answer) == answer, answer
            assert _written("Strike", "reason", answer, folder) == answer, answer
