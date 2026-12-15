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
import hashlib  # noqa: E402

from test_windows_signing import _record, agent_dir  # noqa: E402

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
    def __init__(self, sha, assets, body, draft=False, fail_upload=(), fail_edit=False, edit_meanwhile=None):
        self.sha, self.calls = sha, []
        self.release = {"id": 7, "draft": draft, "body": body, "assets": assets}
        self.fail_upload, self.fail_edit, self.edit_meanwhile = set(fail_upload), fail_edit, edit_meanwhile

    def __call__(self, *args):
        self.calls.append(list(args))
        if args[0] == "api" and "/commits/" in args[1]:
            return json.dumps({"sha": self.sha})
        if args[0] == "api":
            return json.dumps(self.release)
        if args[:2] == ("release", "upload"):
            for spec in args[5:]:
                path = Path(spec.split("#", 1)[0])
                if path.name in self.fail_upload:
                    raise rw.Refused("upload of %s failed" % path.name)
                self.release["assets"].append({"name": path.name, "size": path.stat().st_size, "id": 99,
                                               "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()})
            if self.edit_meanwhile:
                self.release["body"] = self.edit_meanwhile
            return ""
        if args[:2] == ("release", "edit"):
            if self.fail_edit:
                raise rw.Refused("edit failed")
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
    monkeypatch.setattr(rw.windows_sign, "AGENT_SOURCE", agent_dir(tmp_path / "agent"))
    return sha


def test_attach_adds_exactly_the_two_files_labeled_and_the_notes(tmp_path, monkeypatch, capsys):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    rw.attach("0.74.0", gh)
    uploads = [c for c in gh.calls if c[:2] == ["release", "upload"]]
    assert len(uploads) == 2 and {u[2] for u in uploads} == {"v0.74.0"}
    assert [u[5].split("#", 1)[1] for u in uploads] == [
        "Windows installer (PaperPull-0.74.0-setup.exe)", "Windows, no installer (PaperPull-0.74.0.zip)"]
    assert not any("--clobber" in u for u in uploads)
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


def test_a_release_that_has_another_windows_file_or_is_a_draft_is_refused(tmp_path, monkeypatch):
    sha = _checkout(tmp_path, monkeypatch)
    has = [dict(a) for a in MAC] + [{"name": "PaperPull-0.74.0.zip", "size": 1, "id": 3,
                                     "digest": "sha256:" + "0" * 64}]
    with pytest.raises(rw.Refused, match="nothing on a release is replaced"):
        rw.attach("0.74.0", FakeGh(sha, has, SHORTLY.format(v="0.74.0")))
    with pytest.raises(rw.Refused, match="draft"):
        rw.attach("0.74.0", FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"), draft=True))


def test_an_upload_that_fails_halfway_says_what_is_public_and_attach_again_finishes(tmp_path, monkeypatch, capsys):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"), fail_upload={"PaperPull-0.74.0.zip"})
    with pytest.raises(rw.Partly) as stop:
        rw.attach("0.74.0", gh)
    said = str(stop.value)
    assert "PaperPull-0.74.0.zip did not go up" in said
    assert "PaperPull-0.74.0-setup.exe on v0.74.0 is public now" in said and "notes are as they were" in said
    assert gh.release["body"] == SHORTLY.format(v="0.74.0")
    gh.fail_upload.clear()
    gh.calls.clear()
    rw.attach("0.74.0", gh)
    uploads = [c for c in gh.calls if c[:2] == ["release", "upload"]]
    assert [Path(u[5].split("#")[0]).name for u in uploads] == ["PaperPull-0.74.0.zip"], "only what was missing"
    assert gh.release["body"] == rw.windows_notes(SHORTLY.format(v="0.74.0"), "0.74.0")
    assert sorted(a["name"] for a in gh.release["assets"]).count("PaperPull-0.74.0-setup.exe") == 1


def test_notes_that_failed_to_change_are_changed_by_attach_again(tmp_path, monkeypatch):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"), fail_edit=True)
    with pytest.raises(rw.Partly, match="PaperPull-0.74.0-setup.exe, PaperPull-0.74.0.zip on v0.74.0 is public now"):
        rw.attach("0.74.0", gh)
    gh.fail_edit = False
    gh.calls.clear()
    rw.attach("0.74.0", gh)
    assert not any(c[:2] == ["release", "upload"] for c in gh.calls)
    assert gh.release["body"] == rw.windows_notes(SHORTLY.format(v="0.74.0"), "0.74.0")
    gh.calls.clear()
    rw.attach("0.74.0", gh)
    assert not any(c[:2] in (["release", "upload"], ["release", "edit"]) for c in gh.calls), "done is done"


def test_notes_edited_meanwhile_are_never_overwritten(tmp_path, monkeypatch):
    sha = _checkout(tmp_path, monkeypatch)
    theirs = SHORTLY.format(v="0.74.0").replace("Five new apps.", "Five new apps, and a fix.")
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"), edit_meanwhile=theirs)
    with pytest.raises(rw.Partly, match="notes changed since they were read"):
        rw.attach("0.74.0", gh)
    assert gh.release["body"] == theirs
    assert not any(c[:2] == ["release", "edit"] for c in gh.calls)


def test_a_partial_attach_is_never_reported_as_nothing_changed(tmp_path, monkeypatch, capsys):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"), fail_upload={"PaperPull-0.74.0.zip"})
    monkeypatch.setattr(rw, "gh", gh)
    monkeypatch.setattr(rw.attach, "__defaults__", (gh,))
    monkeypatch.setattr(rw.prepare, "__defaults__", (gh,))
    assert rw.main(["attach", "0.74.0"]) == 1
    err = capsys.readouterr().err
    assert "nothing was changed" not in err and "is public now" in err


def test_a_downloads_heading_with_spaces_after_it_gets_the_lines_once(tmp_path):
    old = IN_PLACE.format(v="0.76.0").replace("## Downloads\n", "## Downloads  \n")
    new = rw.windows_notes(old, "0.76.0")
    assert new.count("## Downloads") == 1
    lines = new.splitlines()
    at = lines.index("## Downloads  ")
    assert lines[at + 2:at + 4] == rw.windows_lines("0.76.0") and lines[at + 4].startswith("- **Mac**")
    assert rw.windows_notes(new, "0.76.0") == new


def test_a_lookup_that_fails_after_an_upload_says_the_file_is_public(tmp_path, monkeypatch):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    real = gh.__call__
    uploaded = []

    def flaky(*args):
        if args[:2] == ("release", "upload"):
            uploaded.append(args)
        if args[0] == "api" and "/releases/7" in args[1] and uploaded:
            raise rw.Refused("HTTP 502")
        return real(*args)
    with pytest.raises(rw.Partly) as stop:
        rw.attach("0.74.0", flaky)
    said = str(stop.value)
    assert "could not be read, HTTP 502" in said
    assert "PaperPull-0.74.0-setup.exe may be" in said and "nothing was changed" not in said


@pytest.mark.parametrize("fails_at, error, says", [
    ("upload", subprocess.TimeoutExpired(["gh"], 1800), "setup.exe did not go up, timed out after 1800 s"),
    ("upload", KeyboardInterrupt(), "setup.exe did not go up, stopped by Ctrl-C"),
    ("edit", subprocess.TimeoutExpired(["gh"], 1800), "notes were not changed, timed out after 1800 s"),
    ("edit", OSError("disk /srv/private/x"), "notes were not changed, OSError"),
    ("read", ValueError("not JSON at /mnt/x"), "could not be read, ValueError"),
])
def test_a_timeout_or_any_other_error_after_an_upload_says_what_is_public(tmp_path, monkeypatch, fails_at,
                                                                         error, says):
    """gh gave up after GitHub took the installer, or anything else went
    wrong once a file may be public. The report says what is, never a
    traceback, and attach again finishes."""
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    real = gh.__call__
    once = []

    def failing(*args):
        if not once and fails_at == "upload" and args[:2] == ("release", "upload"):
            once.append(real(*args))
            raise error
        if not once and fails_at == "edit" and args[:2] == ("release", "edit"):
            once.append(1)
            raise error
        if not once and fails_at == "read" and args[0] == "api" and "/releases/7" in args[1]:
            once.append(1)
            raise error
        return real(*args)
    with pytest.raises(rw.Partly) as stop:
        rw.attach("0.74.0", failing)
    said = str(stop.value)
    assert says in said, said
    if fails_at != "read":
        assert "PaperPull-0.74.0-setup.exe" in said.split(" is public now")[0].rsplit(". ", 1)[1], said
    rw.attach("0.74.0", failing)
    names = sorted(a["name"] for a in gh.release["assets"])
    assert names.count("PaperPull-0.74.0-setup.exe") == 1 and names.count("PaperPull-0.74.0.zip") == 1
    assert gh.release["body"] == rw.windows_notes(SHORTLY.format(v="0.74.0"), "0.74.0")


def test_a_windows_bullet_outside_downloads_does_not_stand_for_the_download_lines():
    notes = ("Five new apps.\n\n## Troubleshooting\n\n- **Windows**, if SmartScreen warns, choose More info.\n\n"
             "## Downloads\n\n- **Mac**, x\n\n## Checksums\n\n- **Windows** files are listed above.\n")
    new = rw.windows_notes(notes, "0.74.0")
    downloads = new.split("## Downloads", 1)[1].split("## Checksums", 1)[0]
    assert all(line in downloads for line in rw.windows_lines("0.74.0")), new
    assert new.count("- **Windows**, if SmartScreen warns") == 1
    assert rw.windows_notes(new, "0.74.0") == new, "running it again changes nothing"


def test_notes_never_name_an_installer_taken_away_while_the_zip_went_up(tmp_path, monkeypatch):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    real = gh.__call__

    def removing(*args):
        out = real(*args)
        if args[:2] == ("release", "upload") and "PaperPull-0.74.0.zip#" in args[5]:
            gh.release["assets"] = [a for a in gh.release["assets"] if a["name"] != "PaperPull-0.74.0-setup.exe"]
        return out
    with pytest.raises(rw.Partly, match="PaperPull-0.74.0-setup.exe is no longer on the release"):
        rw.attach("0.74.0", removing)
    assert gh.release["body"] == SHORTLY.format(v="0.74.0")
    assert not any(c[:2] == ["release", "edit"] for c in gh.calls)

    gh.release["assets"].append({"name": "PaperPull-0.74.0-setup.exe", "size": 1, "id": 98,
                                 "digest": "sha256:" + "0" * 64})
    with pytest.raises(rw.Refused, match="not the signed one"):
        rw.attach("0.74.0", gh)


def test_a_notes_edit_that_timed_out_after_github_saved_it_is_reported_done(tmp_path, monkeypatch, capsys):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    real = gh.__call__

    def saved_then_timed_out(*args):
        out = real(*args)
        if args[:2] == ("release", "edit"):
            raise subprocess.TimeoutExpired(["gh"], 1800)
        return out
    rw.attach("0.74.0", saved_then_timed_out)
    out = capsys.readouterr().out
    assert "the notes were changed, though gh said" in out and "done." in out
    assert gh.release["body"] == rw.windows_notes(SHORTLY.format(v="0.74.0"), "0.74.0")


def test_a_coming_shortly_line_outside_downloads_is_left_where_it_is():
    coming = rw.COMING
    notes = ("Five new apps.\n\n## Troubleshooting\n\n%s\n\n## Downloads\n\n- **Mac**, x\n" % coming)
    new = rw.windows_notes(notes, "0.74.0")
    troubleshooting, downloads = new.split("## Downloads", 1)
    assert coming in troubleshooting and coming not in downloads
    assert all(line in downloads for line in rw.windows_lines("0.74.0"))
    assert rw.windows_notes(new, "0.74.0") == new


@pytest.mark.parametrize("verb, says", [("upload", "did not go up, gh release upload timed out after 1800 s"),
                                        ("edit", "notes were not changed, gh release edit timed out after 1800 s")])
def test_a_gh_timeout_says_fixed_words_never_its_command_line(tmp_path, monkeypatch, capsys, verb, says):
    """A TimeoutExpired's own text is the whole command line, with the
    file's or the notes' full local path in it."""
    sha = _checkout(tmp_path, monkeypatch)
    fake = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    real_run = subprocess.run

    def run(cmd, *a, **kw):
        if cmd[0] == "gh":
            raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        return real_run(cmd, *a, **kw)
    monkeypatch.setattr(rw.subprocess, "run", run)

    real_gh = rw.gh

    def gh(*args):
        if args[:2] == ("release", verb):
            return real_gh(*args)
        return fake(*args)
    monkeypatch.setattr(rw, "gh", gh)
    monkeypatch.setattr(rw.attach, "__defaults__", (gh,))
    monkeypatch.setattr(rw.prepare, "__defaults__", (gh,))
    assert rw.main(["attach", "0.74.0"]) == 1
    err = capsys.readouterr().err
    assert says in err, err
    for private in (str(tmp_path), str(Path.home()), "--notes-file", "#Windows"):
        assert private not in err, err


def test_attach_with_both_windows_files_there_still_checks_the_other_files(tmp_path, monkeypatch):
    """Nothing to upload, so only the final read can see a Mac file go."""
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    rw.attach("0.74.0", gh)
    gh.release["body"] = SHORTLY.format(v="0.74.0")
    real = gh.__call__
    reads = []

    def mac_gone(*args):
        if args[0] == "api" and "/releases/7" in args[1]:
            reads.append(1)
            gh.release["assets"] = [a for a in gh.release["assets"] if not a["name"].endswith(".dmg")]
        return real(*args)
    with pytest.raises(rw.Partly, match="other files changed meanwhile"):
        rw.attach("0.74.0", mac_gone)
    assert reads and gh.release["body"] == SHORTLY.format(v="0.74.0")


def test_a_windows_line_for_an_earlier_version_is_put_back_as_this_one_s():
    old = ("Notes.\n\n## Downloads\n\n- **Windows**, PaperPull-0.73.0-setup.exe\n- **Mac**, x\n\n"
           "## Checksums\n")
    new = rw.windows_notes(old, "0.74.0")
    downloads = new.split("## Downloads", 1)[1].split("## Checksums", 1)[0]
    assert "0.73.0" not in downloads and all(line in downloads for line in rw.windows_lines("0.74.0"))
    assert downloads.index("PaperPull-0.74.0-setup.exe") < downloads.index("**Mac**"), "in the old line's place"
    assert rw.windows_notes(new, "0.74.0") == new


def test_an_edit_whose_answer_and_read_back_were_both_lost_says_the_notes_are_unknown(tmp_path, monkeypatch):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    real = gh.__call__
    edited = []

    def lost(*args):
        if edited and args[0] == "api" and "/releases/7" in args[1]:
            raise rw.Refused("gh api failed, exit 1")
        out = real(*args)
        if args[:2] == ("release", "edit"):
            edited.append(1)
            raise subprocess.TimeoutExpired(["gh"], 1800)
        return out
    with pytest.raises(rw.Partly) as stop:
        rw.attach("0.74.0", lost)
    said = str(stop.value)
    assert "whether its notes changed is not known" in said and "notes are as they were" not in said


def test_attach_uploads_the_copy_it_checked_whatever_happens_to_the_folder(tmp_path, monkeypatch):
    """A signing run put the folder back after prepare. What goes up is
    the copy attach took and checked, the signed installer."""
    sha = _checkout(tmp_path, monkeypatch)
    final = rw.signing_folder("0.74.0")
    signed = (final / "PaperPull-0.74.0-setup.exe").read_bytes()
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    real = gh.__call__

    def replaced(*args):
        if args[:2] == ("release", "upload"):
            (final / "PaperPull-0.74.0-setup.exe").write_bytes(b"another installer")
            assert str(final) not in args[5], "never uploaded from the signing folder itself"
        return real(*args)
    rw.attach("0.74.0", replaced)
    setup = [a for a in gh.release["assets"] if a["name"] == "PaperPull-0.74.0-setup.exe"][0]
    assert setup["digest"] == "sha256:" + hashlib.sha256(signed).hexdigest()


def test_a_downloads_heading_in_a_code_block_is_not_the_section():
    notes = ("Notes. Release notes look like this:\n\n```markdown\n## Downloads\n\n- **Mac**, an example\n```\n\n"
             "## Downloads\n\n- **Mac**, x\n")
    new = rw.windows_notes(notes, "0.74.0")
    example, rest = new.split("```\n\n", 1)
    assert "Windows" not in example
    assert all(line in rest for line in rw.windows_lines("0.74.0"))
    v = "0.31.0-kroger.1"
    fenced = "~~~\n## Downloads\n~~~\n\n## Downloads\n\n- **Windows**, PaperPull-%s-setup.exe\n" % v
    with pytest.raises(ValueError, match="ships no Windows files"):
        rw.release_assets.with_downloads(fenced, v)
    only_fenced = "```\n## Downloads\n```\n"
    assert rw.release_assets.with_downloads(only_fenced, "0.31.0").endswith(
        rw.release_assets.downloads_section("0.31.0")), "an example is not the notes' own section"


def test_ctrl_c_before_the_first_upload_says_nothing_changed(tmp_path, monkeypatch, capsys):
    _checkout(tmp_path, monkeypatch)

    def gh(*args):
        raise KeyboardInterrupt
    monkeypatch.setattr(rw.attach, "__defaults__", (gh,))
    monkeypatch.setattr(rw.prepare, "__defaults__", (gh, None))
    assert rw.main(["attach", "0.74.0"]) == 130
    assert capsys.readouterr().err.strip() == "nothing was changed on the release, stopped by Ctrl-C"


def test_a_copy_that_cannot_be_taken_away_never_hides_what_went_public(tmp_path, monkeypatch, capsys):
    """Windows holding the copied installer open, as a permission error
    here, and cleanup raising outright."""
    import shutil
    for how in ("held", "raises"):
        (tmp_path / how).mkdir()
        sha = _checkout(tmp_path / how, monkeypatch)
        gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
        real, copies = gh.__call__, []

        def held(*args):
            if args[:2] == ("release", "upload"):
                copies.append(Path(args[5].split("#", 1)[0]).parent)
                copies[-1].chmod(0o500)
            return real(*args)
        if how == "raises":
            def rmtree(*args, **kwargs):
                raise PermissionError(13, "Permission denied", "/home/pat/x")
            monkeypatch.setattr(shutil, "rmtree", rmtree)
        rw.attach("0.74.0", held)
        if how == "raises":
            monkeypatch.undo()
        assert "done." in capsys.readouterr().out
        assert gh.release["body"] == rw.windows_notes(SHORTLY.format(v="0.74.0"), "0.74.0")
        copies[0].chmod(0o700)
        shutil.rmtree(copies[0].parent)


def test_attach_takes_a_record_whose_stage_manifest_is_beside_it(tmp_path, monkeypatch):
    """A record made before sign kept the manifest in final, its manifest
    in unsigned/ only, as tools/release.sh takes it too."""
    sha = _checkout(tmp_path, monkeypatch)
    final = rw.signing_folder("0.74.0")
    (final.parent / "unsigned").mkdir()
    (final / "stage-manifest.json").rename(final.parent / "unsigned" / "manifest.json")
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    rw.attach("0.74.0", gh)
    assert len([c for c in gh.calls if c[:2] == ["release", "upload"]]) == 2
    assert not (final / "stage-manifest.json").exists(), "the signing folder itself is left as it was"
    (final.parent / "unsigned" / "manifest.json").unlink()
    with pytest.raises(rw.Refused, match="no stage manifest"):
        rw.attach("0.74.0", FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0")))


def _visible(text):
    lines = text.split("\n")
    return [line for line, own in zip(lines, rw.release_assets.outside_code(lines)) if own]


def test_fences_close_as_commonmark_closes_them():
    plain = rw.release_assets.outside_code
    assert plain(["```", "x", "```\t", "y"]) == [False, False, False, True], "a tab after the closing fence"
    assert plain(["```", "```~", "y", "```", "z"]) == [False, False, False, False, True], \
        "backticks with a tilde after them do not close"
    assert plain(["~~~~", "~~~", "x", "~~~~~", "y"]) == [False, False, False, False, True]
    assert plain(["```", "~~~", "x", "```", "y"]) == [False, False, False, False, True]
    assert plain(["   ```", "x", "   ```", "y"]) == [False, False, False, True]
    assert plain(["    ```", "y"]) == [True, True], "four spaces is indented code, never a fence"
    assert plain(["``` a`b", "y"]) == [True, True], "a backtick in the info string is not a fence"
    assert plain(["```", "y"]) == [False, False], "a fence never closed runs to the end"
    notes = "```\nexample\n```\t\n\n## Downloads\n\n- **Mac**, x\n"
    assert all(line in _visible(rw.windows_notes(notes, "0.74.0")) for line in rw.windows_lines("0.74.0"))
    hidden = "```\n```~\n## Downloads\n\n- **Mac**, example\n```\n\n## Downloads\n\n- **Mac**, x\n"
    new = rw.windows_notes(hidden, "0.74.0")
    assert new.split("```\n\n", 1)[0] == hidden.split("```\n\n", 1)[0]
    assert all(line in _visible(new) for line in rw.windows_lines("0.74.0"))
    v = "0.31.0-kroger.1"
    with pytest.raises(ValueError, match="ships no Windows files"):
        rw.release_assets.with_downloads(
            "```\nx\n```\t\n\n## Downloads\n\n- **Windows**, PaperPull-%s-setup.exe\n" % v, v)


def test_a_downloads_section_holding_code_is_left_for_the_maintainer():
    """Where Markdown ends a code block is too easily misread, so a Downloads
    section with one is never changed, nor taken as saying anything."""
    want = rw.windows_lines("0.74.0")
    v = "0.31.0-kroger.1"
    cases = {
        "a fence in a list item, never closed": "## Downloads\n\n- Example\n  ```\n  x\n- **Windows**, "
                                                "PaperPull-%s-setup.exe\n" % v,
        "an indented fence": "## Downloads\n\n  ```\n%s\n  ```\n\n- **Mac**, x\n" % "\n".join(want),
        "a fence of tildes": "## Downloads\n\n~~~\n- **Windows**, an example\n~~~\n\n- **Mac**, x\n",
        "indented code": "## Downloads\n\nLike this:\n\n    - **Windows**, an example\n\n- **Mac**, x\n",
        "a fenced pending paragraph": "## Downloads\n\n```\n**The Windows installer and zip for 0.74.0 will be "
                                      "out shortly.**\n```\n\n- **Mac**, x\n",
    }
    for case, notes in cases.items():
        with pytest.raises(rw.Refused, match="code block"):
            rw.windows_notes(notes, "0.74.0")
        with pytest.raises(ValueError, match="holds a code block"):
            rw.release_assets.with_downloads(notes, v)
    # A list item going on, indented, is not code.
    fine = "## Downloads\n\n- **Mac**, x\n\n    More on the Mac download.\n"
    assert all(line in rw.windows_notes(fine, "0.74.0") for line in want)


def test_a_pending_paragraph_in_a_code_block_anywhere_is_refused():
    """All of the notes are read for it, code blocks included, as where
    one ends is too easily misread."""
    notes = ("Notes say this until then:\n\n```\n**The Windows installer and zip for 0.74.0 will be out "
             "shortly.** Text.\n```\n\n## Downloads\n\n- **Mac**, x\n")
    with pytest.raises(rw.Refused, match="in a code block"):
        rw.windows_notes(notes, "0.74.0")
    later = ("## Troubleshooting\n\n```\nThe Windows installer and zip for 0.74.0 will arrive later.\n```\n\n"
             "## Downloads\n\n- **Mac**, x\n")
    with pytest.raises(rw.Refused, match="words this does not know"):
        rw.windows_notes(later, "0.74.0")


def test_pre_and_code_tags_in_downloads_are_refused_and_a_code_span_is_not():
    v = "0.31.0-kroger.1"
    for tag in ("<pre>", "<PRE class=x>", "<code>", "<Code>"):
        notes = "## Downloads\n\n%s\n- **Windows**, an example\n</pre>\n\n- **Mac**, x\n" % tag
        with pytest.raises(rw.Refused, match="holds a code block"):
            rw.windows_notes(notes, "0.74.0")
        with pytest.raises(ValueError, match="holds a code block"):
            rw.release_assets.with_downloads(notes, v)
    span = "## Downloads\n\n```paperpull --help``` prints usage.\n\n- **Mac**, x\n"
    assert all(line in rw.windows_notes(span, "0.74.0") for line in rw.windows_lines("0.74.0"))
    assert rw.release_assets.with_downloads(span, v) == span
    for fence in ("```", "   ```python", "~~~ a`b", "````"):
        notes = "## Downloads\n\n%s\nx\n\n- **Mac**, x\n" % fence
        with pytest.raises(rw.Refused, match="holds a code block"):
            rw.windows_notes(notes, "0.74.0")


def test_ctrl_c_after_the_notes_were_saved_says_they_were(tmp_path, monkeypatch, capsys):
    sha = _checkout(tmp_path, monkeypatch)
    gh = FakeGh(sha, [dict(a) for a in MAC], SHORTLY.format(v="0.74.0"))
    monkeypatch.setattr(rw.attach, "__defaults__", (gh,))
    monkeypatch.setattr(rw.prepare, "__defaults__", (gh, None))

    import builtins

    def say(*args, **kwargs):
        if args and str(args[0]).startswith("done."):
            raise KeyboardInterrupt
        builtins.print(*args, **kwargs)
    monkeypatch.setattr(rw, "print", say, raising=False)
    assert rw.main(["attach", "0.74.0"]) == 1
    err = capsys.readouterr().err
    assert gh.release["body"] == rw.windows_notes(SHORTLY.format(v="0.74.0"), "0.74.0")
    assert "stopped by Ctrl-C" in err and "its notes say so now" in err and "as they were" not in err