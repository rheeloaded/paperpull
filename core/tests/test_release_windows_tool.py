"""tools/release_windows.py adds the signed Windows files to a release
already published without them (0.74.0 to 0.77.0), from the signing
record of exactly the tag's commit, and changes nothing else on it but
the notes' Windows lines."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import release_windows as rw  # noqa: E402
from test_windows_signing import _record  # noqa: E402

# The shapes the four releases' notes have, shortened.
SHORTLY = """Five new apps.

**The Windows installer and zip for {v} will be out shortly.** PaperPull is moving to a new code signing certificate for Windows. The Mac and PaperPull Server downloads are here now.

## New

- Something.

## Downloads

- **Windows**, coming shortly with the new signing certificate. Until then, [0.73.0](https://github.com/rheeloaded/paperpull/releases/tag/v0.73.0) has the installer and the zip.
- **Mac**, `PaperPull-{v}-arm64.dmg`. For Macs with Apple Silicon, signed and notarized.
- **PaperPull Server**, `PaperPull-Server-{v}.zip`. The two setup files.
"""
IN_PLACE = """comdirect reads its PostBox.

**The signed Windows installer and zip for {v} follow once the new code signing certificate is in place.** Until then, Windows users can keep using 0.73.0. An unsigned Windows build of {v} is on its own pre-release. The Mac and PaperPull Server downloads are here now.

## Fixed

- Something.

## Downloads

- **Mac**, `PaperPull-{v}-arm64.dmg`. For Macs with Apple Silicon, signed and notarized.
- **PaperPull Server**, `PaperPull-Server-{v}.zip`. The two setup files.
"""


@pytest.mark.parametrize("shape", [SHORTLY, IN_PLACE])
def test_the_notes_say_windows_is_here_and_list_its_two_files(shape):
    old = shape.format(v="0.74.0")
    new = rw.windows_notes(old, "0.74.0")
    assert rw.HERE_NOW.format(v="0.74.0") in new
    assert "will be out shortly" not in new and "follow once" not in new and "coming shortly" not in new
    lines = new.splitlines()
    downloads = lines[lines.index("## Downloads") + 2:]
    assert downloads[:2] == rw.windows_lines("0.74.0")
    assert downloads[2].startswith("- **Mac**"), "the Windows lines come first, as a new release has them"
    # Everything else stays as it was.
    kept = [line for line in old.splitlines() if "Windows" not in line]
    assert [line for line in lines if "Windows" not in line] == kept
    assert rw.windows_notes(new, "0.74.0") == new, "running it again changes nothing"


def test_the_paragraph_names_the_one_time_install_by_hand():
    text = rw.HERE_NOW.format(v="0.77.0")
    assert "PaperPull-0.77.0-setup.exe" in text and "will not update itself" in text


def test_notes_it_does_not_understand_are_refused():
    with pytest.raises(rw.Refused, match="no Downloads"):
        rw.windows_notes("Just words.", "0.74.0")
    with pytest.raises(rw.Refused, match="words this does not know"):
        rw.windows_notes("**The Windows installer and zip for 0.74.0 arrive next week.**\n\n## Downloads\n\n- **Mac**, x\n",
                         "0.74.0")


class FakeGh:
    def __init__(self, sha, assets, body, draft=False):
        self.sha, self.calls = sha, []
        self.release = {"id": 7, "draft": draft, "body": body, "assets": assets}

    def __call__(self, *args):
        self.calls.append(list(args))
        if args[0] == "api" and "/commits/" in args[1]:
            return json.dumps({"sha": self.sha})
        if args[0] == "api":
            return json.dumps(self.release)
        if args[:2] == ("release", "upload"):
            for spec in args[5:]:
                path = Path(spec.split("#", 1)[0])
                self.release["assets"].append({"name": path.name, "size": path.stat().st_size, "id": 99})
            return ""
        if args[:2] == ("release", "edit"):
            self.release["body"] = Path(args[args.index("--notes-file") + 1]).read_text(encoding="utf-8")
            return ""
        raise AssertionError(args)


MAC = [{"name": "PaperPull-0.74.0-arm64.dmg", "size": 10, "label": "Mac", "id": 1},
       {"name": "PaperPull-Server-0.74.0.zip", "size": 5, "label": "Server", "id": 2}]


def _checkout(tmp_path, monkeypatch, record_commit=None):
    root = tmp_path / "checkout"
    root.mkdir()
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]
    subprocess.run(git + ["init", "-q"], check=True)
    (root / "VERSION").write_text("0.74.0\n")
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-q", "-m", "v"], check=True)
    subprocess.run(git + ["tag", "v0.74.0"], check=True)
    sha = subprocess.run(git + ["rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    _record(root / ".release" / "windows-signing" / "0.74.0" / "final", version="0.74.0",
            commit=record_commit or sha)
    monkeypatch.setattr(rw, "HERE", root)
    return sha


def test_attach_adds_exactly_the_two_files_labeled_and_the_notes(tmp_path, monkeypatch, capsys):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    rw.attach("0.74.0", gh)
    uploads = [c for c in gh.calls if c[:2] == ["release", "upload"]]
    assert len(uploads) == 1 and uploads[0][2] == "v0.74.0"
    assert [s.split("#", 1)[1] for s in uploads[0][5:]] == [
        "Windows installer (PaperPull-0.74.0-setup.exe)", "Windows, no installer (PaperPull-0.74.0.zip)"]
    assert "--clobber" not in uploads[0]
    assert not any(c[:2] in (["release", "delete"], ["release", "delete-asset"]) for c in gh.calls)
    assert gh.release["body"] == rw.windows_notes(SHORTLY.format(v="0.74.0"), "0.74.0")
    assert [a for a in gh.release["assets"] if a["id"] in (1, 2)] == MAC


def test_plan_changes_nothing(tmp_path, monkeypatch, capsys):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], IN_PLACE.format(v="0.74.0"))
    rw.show(rw.prepare("0.74.0", gh))
    assert all(c[0] == "api" for c in gh.calls)
    out = capsys.readouterr().out
    assert "adds PaperPull-0.74.0-setup.exe" in out and "+- **Windows**" in out


def test_a_record_for_another_commit_is_refused_before_anything_changes(tmp_path, monkeypatch):
    sha = _checkout(tmp_path, monkeypatch, record_commit="f" * 40)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    with pytest.raises(rw.Refused, match="for commit"):
        rw.attach("0.74.0", gh)
    assert all(c[0] == "api" for c in gh.calls)


def test_a_tag_github_holds_elsewhere_is_refused(tmp_path, monkeypatch):
    _checkout(tmp_path, monkeypatch)
    gh = FakeGh("e" * 40, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    with pytest.raises(rw.Refused, match="on GitHub"):
        rw.attach("0.74.0", gh)


def test_a_release_that_has_a_windows_file_or_is_a_draft_is_refused(tmp_path, monkeypatch):
    sha = _checkout(tmp_path, monkeypatch)
    has = [dict(a) for a in MAC] + [{"name": "PaperPull-0.74.0.zip", "size": 1, "id": 3}]
    with pytest.raises(rw.Refused, match="nothing on a release is replaced"):
        rw.attach("0.74.0", FakeGh(sha, has, SHORTLY.format(v="0.74.0")))
    with pytest.raises(rw.Refused, match="draft"):
        rw.attach("0.74.0", FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"), draft=True))
