"""A list that stops says which check stopped it, and what the person can do,
in fixed words, on screen and in the failure file (#308).

A stop's own text can hold a count, an exception's kind or a page's words, so
it is not printed. Each app below is run in a process of its own, since they
share module names, with a site layer whose list stops for a reason that
holds things no log may, and a code. Both the listing and the list read again
while documents download are run.
"""
import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TEXT = "SECRETWORDS of the page at https://bank.example/a/9917 in /home/jane/Bank"
OURS = "a check of our own"

# App by app, stops with a step of their own: the words the site layer gives
# the stop, and what the person is told.
STEPS = {
    "bwbank": {"LIST_NARROWED": "Clear the Postfach search and select Gesamtzeitraum first.",
               "ROWS_SELECTED": "Clear any selected rows in the Postfach first."},
    "cloudflare": {"rate limited": "limiting invoice requests. Try again later.",
                   "history refused": "may not have billing access to this account",
                   "other account open": "Reopen the Cloudflare account that owns this invoice."},
    "hanseatic": {"NOT_OPEN": "Open the Postbox in the Hanseatic Bank browser and run again."},
    "kaiser": {"NOT_OPEN": "Open Kaiser Permanente's My Documents page",
               "KEPT_RESIZING": "Wait for My Documents to settle and try again.",
               "PDF_UNFINISHED": "Run Continue to try it again."},
}
APPS = ("alpaca", "amazonvisa", "bbva", "bilt", "bwbank", "cetera", "chasebusiness", "cloudflare",
        "coinbase", "direkt1822", "dkb", "firsthorizon", "hanseatic", "irs", "kaiser")

RUN = r"""
import contextlib, importlib, io, json, sys
from pathlib import Path
from unittest import mock
app, out, text, codes = sys.argv[1], Path(sys.argv[2]), sys.argv[3], json.loads(sys.argv[4])
sys.path.insert(0, str(Path.cwd()))
docs, site = importlib.import_module(app + "_docs"), importlib.import_module(app + "_site")
told = []
for n, code in enumerate(codes):
    code = getattr(site, code, code)
    word = "kind" if app == "cloudflare" else "code"
    for again in (False, True):
        folder = out / ("%d-%s" % (n, again))
        folder.mkdir(parents=True)
        config = folder / "config.json"
        config.write_text(json.dumps({"output_dir": str(folder / "out"), "owner": "Jane",
                                      "profile_dir": str(folder / "profile")}), encoding="utf-8")
        run = docs.App(docs.build_parser().parse_args(["--config", str(config), "--discover"]))
        page = mock.MagicMock()
        for name in ("page", "_on_its_site"):
            setattr(run, name, lambda *a, **k: page)
        run.check_session = lambda *a, **k: None
        stop = site.ListStopped(text, **{word: code})
        fakes = {"collect_download_docs": mock.Mock(side_effect=stop),
                 "collect_documents": mock.Mock(side_effect=stop), "goto_documents": lambda *a, **k: True,
                 "looks_signed_out": lambda *a, **k: False, "account_tag": lambda *a, **k: "tag",
                 "list_source_url": lambda *a, **k: "", "ensure_statements": lambda *a, **k: True}
        with contextlib.ExitStack() as undo, contextlib.redirect_stdout(io.StringIO()) as said:
            for name, fake in fakes.items():
                if hasattr(site, name):
                    undo.enter_context(mock.patch.object(site, name, fake))
            left = None
            try:
                if not again:
                    run.cmd_discover()
                elif app == "hanseatic":
                    run.list_changed(stop, "read the postbox again", "could not be read again whole")
                elif hasattr(run, "list_changed"):
                    run.list_changed(stop)
                else:
                    raise site._page_stopped(stop)
            except BaseException as e:
                left = type(e).__name__
                print(" ".join(getattr(e, "lines", None) or []))
        files = [json.loads(f.read_text(encoding="utf-8")) for f in folder.rglob("failure-*.json")]
        logs = "".join(f.read_text(encoding="utf-8") for f in folder.rglob("*.log"))
        told.append({"code": code, "again": again, "left": left, "said": " ".join(said.getvalue().split()),
                     "files": files, "logs": logs, "shared": hasattr(run, "list_changed")})
Path(out / "told.json").write_text(json.dumps(told), encoding="utf-8")
"""


@pytest.mark.parametrize("app", APPS)
def test_a_list_stop_names_its_check_and_the_next_step_and_never_its_text(tmp_path, app):
    codes = [OURS, *STEPS.get(app, {})]
    done = subprocess.run([sys.executable, "-c", RUN, app, str(tmp_path), TEXT, json.dumps(codes)],
                          cwd=ROOT / "apps" / app, env={**os.environ, "PYTHONPATH": str(ROOT / "core")},
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    told = json.loads((tmp_path / "told.json").read_text(encoding="utf-8"))
    assert len(told) == 2 * len(codes)
    steps = [None, *STEPS.get(app, {}).values()]
    for n, run in enumerate(told):
        assert run["left"], run
        assert "(%s)" % run["code"] in run["said"], run["said"]
        if steps[n // 2]:
            assert steps[n // 2] in run["said"], run["said"]
        for word in ("SECRETWORDS", "9917", "bank.example", "/home/jane"):
            assert word not in run["said"] + run["logs"] + json.dumps(run["files"]), word
        if run["again"] and not run["shared"]:
            continue        # a pressing.Stop, whose file the core writes
        [file] = run["files"]
        held = file["extra"]["list_stop"]
        assert (held["kind"] if app == "cloudflare" else held) == run["code"], file["extra"]


@pytest.mark.parametrize("app", ["amazonvisa", "bbva", "direkt1822"])
def test_every_reason_the_in_page_script_fails_with_is_known(app):
    """The script answers with a reason of its own, and only one listed in
    _BRIDGE_WORDS is said. One left off would be said as no answer."""
    tree = ast.parse((ROOT / "apps" / app / (app + "_site.py")).read_text(encoding="utf-8"))
    held = {n.targets[0].id: n.value for n in tree.body
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)}
    script = ast.literal_eval(held["_API_JS"]) if isinstance(held["_API_JS"], ast.Constant) else "".join(
        n.value for n in ast.walk(held["_API_JS"]) if isinstance(n, ast.Constant) and isinstance(n.value, str))
    fails = {w.strip() for w in re.findall(
        r'(?:fail\(|new Error\()(?:[^"()]*\? )?"([^"]+)"', script)} - {"SESSION_EXPIRED"}
    assert len(fails) > 10
    assert fails == set(ast.literal_eval(held["_BRIDGE_WORDS"].args[0]))
