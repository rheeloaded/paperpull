"""Build a first shell in a small checkout. Never run a real account."""
import json
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import new_app

ARGS = ["Cedar Harbor", "CA", "www.cedar.example", "docs.cedar.example", "--group", "bills"]
SLUG = "cedarharbor"


@pytest.fixture
def checkout(tmp_path):
    for name in ("README.md", "PROVIDERS.md", "gui/providers.json", "docs/app-patterns.json",
                 "core/tests/test_app_patterns_catalog.py", "core/tests/test_every_app_guard.py",
                 "core/tests/test_signin_watch.py", "gui/tests/test_a_first_shell_in_the_panel.py",
                 "core/tests/test_every_app_stops_when_its_list_stops_while_it_downloads.py"):
        dest = tmp_path / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / name, dest)
    for name in new_app.FILES:
        dest = tmp_path / "apps/progressive" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / "apps/progressive" / name, dest)
    for name in ("config.json", "progress.json", "Diagnostics/recording.json",
                 "private.pdf", "extra.py", "tests/test_private.py", "browser-profile/Cookies"):
        path = tmp_path / "apps/progressive" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("private-canary", encoding="utf-8")
    return tmp_path


def read(path):
    return path.read_text(encoding="utf-8")


def test_the_app_is_found_and_offers_only_a_first_shell(checkout):
    new_app.main(ARGS, checkout)
    app = checkout / "apps" / SLUG
    listing = subprocess.check_output(
        [sys.executable, str(REPO / "paperpull.py"), "--root", str(checkout / "apps"), "list"],
        cwd=checkout, text=True)
    assert SLUG in listing and "Cedar Harbor" in listing
    cards = json.loads(read(checkout / "gui/providers.json"))["providers"]
    assert cards[SLUG]["group"] == "bills"
    assert cards[SLUG]["tested"] is False and cards[SLUG]["shell"] is True
    for name in ("README.md", "PROVIDERS.md"):
        row, = [line for line in read(checkout / name).splitlines() if f"[`{SLUG}`]" in line]
        assert "Cedar Harbor | Canada |" in row and "untested" in row.lower()
    assert "NOT_MAPPED" in read(app / f"{SLUG}_site.py")
    guide = read(app / "README.md")
    assert "Not built" in guide
    assert "check the recording for private details and attach it to the provider's issue" in " ".join(guide.split())
    for name in ("setup", "login"):
        assert b"\r\n" in (app / f"{name}.bat").read_bytes()
        assert os.access(app / f"{name}.command", os.X_OK)
    assert f"{SLUG}_docs.py --open-browser" in read(app / "login.command")


def test_only_reviewed_sources_and_example_settings_are_used(checkout):
    other = checkout / "apps/other"
    other.mkdir()
    (other / "config.example.json").write_text('{"cdp_url":"http://127.0.0.1:9360"}')
    new_app.main(ARGS, checkout)
    app = checkout / "apps" / SLUG
    config = json.loads(read(app / "config.example.json"))
    original = json.loads(read(checkout / "apps/progressive/config.example.json"))
    assert config == dict(original, cdp_url="http://127.0.0.1:9361",
                          profile_dir="./cedarharbor-browser-profile",
                          document_types=["Statement", "Other Document"])
    assert config["cdp_url"] == "http://127.0.0.1:9361"
    assert config["profile_dir"] == "./cedarharbor-browser-profile"
    assert config["owner"] == "" and config["output_dir"] == "."
    assert not (app / "config.json").exists()
    for path in app.rglob("*"):
        if path.is_file():
            assert "private-canary" not in read(path)
            assert "progressive" not in read(path).lower()
            assert "#369" not in read(path)


def test_generated_tests_exercise_the_stops_and_the_imports(checkout):
    new_app.main(ARGS, checkout)
    app = checkout / "apps" / SLUG
    result = subprocess.run([sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests"],
                            cwd=app, env=dict(os.environ, PYTHONPATH=str(REPO / "core")),
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    assert result.returncode == 0, result.stdout
    assert "passed" in result.stdout and "skipped" not in result.stdout
    subprocess.run([sys.executable, "-c", '''
import cedarharbor_site as site
import storage
assert storage.SPEC.countries == ("CA",)
assert site.is_safe_url("https://docs.cedar.example/a")
assert not site.is_safe_url("https://another.docs.cedar.example/a")
assert not site.is_safe_control("Pay now | Download PDF")
for action in (site.collect_documents, site.download_document):
    try:
        action(object())
    except site.NotBuilt as error:
        assert "not built yet" in str(error)
        for message in (str(error), site.NOT_MAPPED):
            assert "check the recording for private details and attach it to the provider's issue" in message
    else:
        raise AssertionError("a shell must refuse")
'''], cwd=app, check=True, env=dict(os.environ, PYTHONPATH=str(REPO / "core")))


def test_the_blocklist_refuses_account_actions_even_beside_a_document_label(checkout):
    new_app.main(ARGS, checkout)
    site = runpy.run_path(str(checkout / "apps" / SLUG / f"{SLUG}_site.py"))
    forbidden = site["FORBIDDEN_CONTROL_RE"]
    assert not forbidden.search("Download PDF")
    for label in ("Pay now", "Transfer", "Wire", "Withdraw", "Redeem", "Buy", "Place order",
                  "Upload", "Go paperless", "Enroll", "Dispute", "Edit", "Change", "Update",
                  "Submit", "Confirm", "Delete", "Cancel", "Close account", "Close my account",
                  "Mark as read", "Sign out"):
        assert forbidden.search("Download PDF | " + label), label


def test_shell_registration_only_adds_names_and_diagnose_uses_the_same_scope(checkout):
    old = {p: read(p).splitlines() for p in checkout.glob("*/tests/test*.py")}
    new_app.main(ARGS, checkout)
    for path, lines in old.items():
        new = read(path)
        compile(new, str(path), "exec")
        assert new.count(SLUG) == 1 and [s for s in new.splitlines() if SLUG not in s] == lines
    engine = read(checkout / "apps/cedarharbor/cedarharbor_docs.py")
    assert engine.count("keep=scope.period_filter(self.args, self.config)") >= 2


def snapshot(root):
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("name", ["List", "Login", "Dry Run"])
def test_a_command_cannot_be_an_app_name(checkout, name):
    before = snapshot(checkout)
    with pytest.raises(SystemExit, match="command"):
        new_app.main([name, *ARGS[1:]], checkout)
    assert snapshot(checkout) == before


def test_a_file_in_place_of_the_notes_folder_leaves_no_app(checkout):
    notes = checkout / ".paperpull-contrib"
    notes.write_text("keep this", encoding="utf-8")
    before = snapshot(checkout)
    with pytest.raises(SystemExit, match="notes"):
        new_app.main(ARGS, checkout)
    assert not (checkout / "apps" / SLUG).exists()
    assert snapshot(checkout) == before
    notes.rename(checkout / "old-notes")
    new_app.main(ARGS, checkout)
    assert (notes / "cedarharbor-starter.md").is_file()


@pytest.mark.parametrize("collision", ["folder", "entry", "card", "provider", "notes", "changed source", "port", "table"])
def test_a_conflict_changes_nothing(checkout, collision):
    if collision == "folder":
        (checkout / "apps/CedarHarbor").mkdir()
    elif collision == "entry":
        (checkout / "apps/other").mkdir()
        (checkout / "apps/other/cedarharbor_receipts.py").touch()
    elif collision == "notes":
        (checkout / ".paperpull-contrib").mkdir()
        (checkout / ".paperpull-contrib/cedarharbor-starter.md").write_text("keep my notes")
    elif collision == "card":
        path = checkout / "gui/providers.json"
        path.write_text(read(path).replace('"cibc":', '"cedarharbor":'), encoding="utf-8")
    elif collision == "provider":
        other = checkout / "apps/other"
        other.mkdir()
        (other / "storage.py").write_text("provider='Cedar Harbor'")
    elif collision == "table":
        path = checkout / "README.md"
        with path.open("a", encoding="utf-8") as table:
            table.write("| [`former`](apps/former) | Cedar Harbor | Canada | Bills | Pending |\n")
    elif collision == "port":
        (checkout / "apps/other").mkdir()
        (checkout / "apps/other/config.example.json").write_text('{"cdp_url":"http://127.0.0.1:9399"}')
    else:
        (checkout / "apps/progressive/progressive_site.py").write_text("private-canary")
    before = snapshot(checkout)
    with pytest.raises(SystemExit):
        new_app.main(ARGS, checkout)
    assert snapshot(checkout) == before
    assert not (checkout / "apps" / SLUG).exists() or collision == "folder"


def test_even_a_second_spelling_cannot_replace_an_app(checkout):
    new_app.main(ARGS, checkout)
    before = snapshot(checkout)
    with pytest.raises(SystemExit):
        new_app.main(["Cedar-Harbor", *ARGS[1:]], checkout)
    assert snapshot(checkout) == before


def test_the_reading_guide_can_never_be_the_checkpoint(checkout):
    new_app.main(["Checkpoint", *ARGS[1:]], checkout)
    notes = checkout / ".paperpull-contrib"
    assert not (notes / "checkpoint.md").exists()
    assert (notes / "checkpoint-starter.md").is_file()


def test_supplied_names_and_hosts_are_literals_even_when_they_contain_template_words(checkout):
    new_app.main(["Fern's & Pine", "US", "www.fern.example", "progressive.fern.example",
                  "--group", "shopping"], checkout)
    app = checkout / "apps/fernspine"
    for file in app.glob("*.py"):
        compile(read(file), str(file), "exec")
    assert 'provider="Fern\'s & Pine"' in read(app / "storage.py")
    assert "progressive.fern.example" in read(app / "fernspine_site.py")
    assert "Fern's ^& Pine" in read(app / "login.bat")


@pytest.mark.parametrize("index,value", [
    (0, "../escape"), (0, "x$(id)"), (0, "CON"), (0, "Name\nextra"), (1, "ZZ"),
    (2, "https://bank.example/secret"), (2, "person@bank.example"), (2, "*.example"),
    (2, "127.0.0.1"), (3, "bank.example:443"), (3, "bank.example?token"),
])
def test_only_public_names_and_plain_hosts(checkout, index, value):
    args = ARGS.copy()
    args[index] = value
    with pytest.raises(SystemExit):
        new_app.main(args, checkout)
    assert not (checkout / "apps" / SLUG).exists()


@pytest.mark.parametrize("answers,example,pattern", [
    ([], "marcus", "Start on the open page"),
    (["--pdf", "yes", "--years", "yes"], "marcus", "Year or date bounds"),
    (["--new-tab", "yes"], "wellsfargo", "New tab or popup"),
    (["--print-only", "yes"], "costco", "Print a page"),
    (["--pages", "yes"], "starlink", "Next page or offset"),
    (["--accounts", "many"], "ing", "Several accounts or cards"),
    (["--marks-read", "yes", "--pdf", "yes"], "ing", "Defer unread messages"),
])
def test_notes_hold_one_example_and_only_the_patterns_needed(checkout, answers, example, pattern):
    new_app.main(ARGS + answers, checkout)
    notes = read(checkout / ".paperpull-contrib/cedarharbor-starter.md")
    assert pattern in notes and f"apps/{example}/" in notes
    assert "pytest" in notes and "cd apps/cedarharbor" in notes and "test_every_app_url_guard" in notes
    assert "GraphQL" not in notes and "private-canary" not in notes
    if not answers:
        assert "unknown" in notes and "Browser download" not in notes
    paths = [line.removeprefix("- ") for line in notes.splitlines() if line.startswith("- apps/")]
    assert len(paths) == 3
    assert all(p.startswith(f"apps/{example}/") and (REPO / p).is_file() for p in paths)


def test_the_guide_uses_the_questions_the_starter_knows():
    guide = read(REPO / "docs/contribute/decision-guide.md")
    assert "I don't know" in guide
    for option, question in new_app.QUESTIONS.items():
        assert question in guide and f"`--{option}`" in guide
