"""The handoffs should work from a checkout, even before opening a browser."""
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GUIDE = REPO / "docs/contribute"


def read(path):
    return path.read_text(encoding="utf-8")


def test_the_two_choices_lead_to_the_guide_in_order():
    page = read(REPO / "README.md")
    start = page.index("Help PaperPull support your bank, store, or service.")
    assert start < page.index("Help someone add it.") < page.index("Build it with your AI assistant.")
    assert "(docs/contribute/README.md" in page
    assert "AGENTS.md" in read(REPO / "CLAUDE.md")
    assert "docs/contribute/assistant.md" in read(REPO / "AGENTS.md")


def test_the_guide_and_every_reference_reach_real_files():
    pages = list(GUIDE.glob("*.md")) + [REPO / name for name in ("AGENTS.md", "CLAUDE.md")]
    assert {p.name for p in pages} >= {"README.md", "decision-guide.md", "assistant.md", "prompt.md",
                                       "alternatives.md", "walkthrough.md"}
    links = set()
    for page in pages:
        for link in re.findall(r"\]\(([^)]+)\)", read(page)):
            if link.startswith("https://"):
                continue
            name, _, section = link.partition("#")
            path = (page.parent / name).resolve() if name else page
            assert path.is_relative_to(REPO) and path.exists(), (page, link)
            if section:
                headings = re.findall(r"^#+ (.+)$", read(path), re.M)
                assert section in {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
                                   for h in headings}, (page, link)
            links.add(path.name)
    assert {"app-patterns.md", "app-patterns.json", "new_app.py"} <= links


def test_the_checkpoint_stays_out_of_history():
    path = ".paperpull-contrib/checkpoint.md"
    for name in ("assistant.md", "prompt.md"):
        assert path in read(GUIDE / name)
    assert "/.paperpull-contrib/" in read(REPO / ".gitignore")
    if (REPO / ".git").exists():
        subprocess.run(["git", "check-ignore", "-q", path], cwd=REPO, check=True)


def test_the_checkout_panel_starts_with_separate_settings_and_apps():
    guide = read(GUIDE / "assistant.md")
    assert '$env:APPS_ROOT = $null' in guide
    assert '$env:PAPERPULL_CONTRIB_DIR = "$HOME/PaperPull-contrib"' in guide
    assert 'APPS_ROOT= PAPERPULL_CONTRIB_DIR="$HOME/PaperPull-contrib"' in guide
    assert "--app-dir gui --port 8766" in guide
    for page in (guide, read(GUIDE / "alternatives.md")):
        assert "run_gui." not in page


def test_the_guide_says_to_check_the_recording_before_attaching_it():
    for path in (REPO / "CONTRIBUTING.md", REPO / "docs/testing-a-provider.md",
                 GUIDE / "README.md", GUIDE / "assistant.md", GUIDE / "alternatives.md"):
        text = " ".join(read(path).lower().split())
        check = text.index("name, account numbers, addresses or amounts")
        attach = text.index("attach", check)
        assert "remove or hide" in text[check:attach], path
        assert "provider's issue" in text[attach:], path
        assert "never paste a recording, log or support file into an online chat unless" in text, path
        assert "checked what it contains" in text, path


def test_recording_instructions_do_not_tell_people_to_withhold_the_file():
    paths = [REPO / name for name in ("CONTRIBUTING.md", "README.md", "PROVIDERS.md", "CHANGELOG.md",
                                      "docs/testing-a-provider.md", "docs/adding-a-provider.md",
                                      "gui/static/app.js", "gui/static/index.html",
                                      "core/paperpull_core/recorder.py", "tools/new_app.py")]
    paths.extend(GUIDE.glob("*.md"))
    paths.extend((REPO / ".github/ISSUE_TEMPLATE").glob("*.yml"))
    paths.extend((REPO / "apps").glob("*/README.md"))
    paths.extend((REPO / "apps").glob("*/*_site.py"))
    for path in paths:
        text = " ".join(read(path).lower().split())
        assert not re.search(r"keep (?:the )?recordings? (?:private|local)", text), path


def test_a_request_can_precede_testing_and_only_checked_recordings_go_on_issues():
    for name in ("ISSUE_TEMPLATE/provider-request.yml", "ISSUE_TEMPLATE/build-a-provider.yml",
                 "PULL_REQUEST_TEMPLATE.md"):
        text = " ".join(read(REPO / ".github" / name).lower().split())
        for phrase in ("sha", "results", "limitations", "live", "not run", "logs", "recordings"):
            assert phrase in text, (name, phrase)
        assert "cdp port" not in text
        if name.endswith(".yml"):
            assert text.index("remove or hide") < text.index("attach")
        else:
            assert "attach" not in text
