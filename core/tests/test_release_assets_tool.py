"""tools/release_assets.py, what a release carries besides its packages.

The server's setup files come from the release's own tag and nothing else,
every file in the Assets list says what it is for, and the notes end with a
Downloads section once. tools/release.sh uses all three, so a release made
with it looks the way 0.43.0 was put right by hand after it was published.
"""
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import release_assets  # noqa: E402

COMPOSE = b"name: paperpull\nservices:\n  paperpull:\n    image: example\n"
HTTPS = b"name: paperpull\nservices:\n  proxy:\n    image: caddy\n"
CADDYFILE = b"{$PAPERPULL_NAMES} {\n\ttls internal\n}\n"
PROFILE = b'{"defaultAction": "SCMP_ACT_ERRNO"}\n'


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c",
                    "user.email=test@example.invalid", "-c", "core.autocrlf=false", *args],
                   check=True, capture_output=True)


def tagged_repo(tmp_path):
    """A repo whose tag v9.9.9 holds the server's files, and whose working
    copy has moved on since, as a checkout does between a tag and its
    release."""
    repo = tmp_path / "repo"
    (repo / "server").mkdir(parents=True)
    (repo / "server" / "compose.yaml").write_bytes(COMPOSE)
    (repo / "server" / "compose.https.yaml").write_bytes(HTTPS)
    (repo / "server" / "Caddyfile").write_bytes(CADDYFILE)
    (repo / "server" / "seccomp-chrome.json").write_bytes(PROFILE)
    (repo / "server" / "Dockerfile").write_bytes(b"FROM scratch\n")
    (repo / "VERSION").write_bytes(b"9.9.9\n")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "the release")
    git(repo, "tag", "v9.9.9")
    (repo / "server" / "compose.yaml").write_bytes(b"changed after the tag\n")
    return repo


def test_the_server_kit_is_the_tags_setup_files_and_a_note(tmp_path):
    repo = tagged_repo(tmp_path)
    out = release_assets.server_kit("9.9.9", tmp_path / "flat", repo=repo)

    assert out == tmp_path / "flat" / "PaperPull-Server-9.9.9.zip"
    with zipfile.ZipFile(out) as z:
        files = {n for n in z.namelist() if not n.endswith("/")}
        assert files == {"PaperPull-Server-9.9.9/compose.yaml",
                         "PaperPull-Server-9.9.9/compose.https.yaml",
                         "PaperPull-Server-9.9.9/Caddyfile",
                         "PaperPull-Server-9.9.9/seccomp-chrome.json",
                         "PaperPull-Server-9.9.9/README.txt"}
        assert z.read("PaperPull-Server-9.9.9/compose.yaml") == COMPOSE, \
            "the tag's compose.yaml, never the working copy's, and with LF endings"
        assert z.read("PaperPull-Server-9.9.9/compose.https.yaml") == HTTPS
        assert z.read("PaperPull-Server-9.9.9/Caddyfile") == CADDYFILE
        assert z.read("PaperPull-Server-9.9.9/seccomp-chrome.json") == PROFILE
        note = z.read("PaperPull-Server-9.9.9/README.txt").decode("utf-8")
    assert "https://github.com/rheeloaded/paperpull/blob/v9.9.9/SERVER.md" in note


def test_every_asset_a_release_carries_says_what_it_is_for():
    for name, use in (("PaperPull-1.2.3-setup.exe", "Windows installer"),
                      ("PaperPull-1.2.3.zip", "Windows, no installer"),
                      ("PaperPull-1.2.3-arm64.dmg", "Mac with Apple Silicon"),
                      ("PaperPull-1.2.3-x86_64.dmg", "Mac with an Intel processor"),
                      ("PaperPull-Server-1.2.3.zip", "PaperPull Server setup files")):
        assert release_assets.label(name, "1.2.3") == "%s (%s)" % (use, name)
    assert release_assets.label("SHA256SUMS.txt", "1.2.3") == "SHA256SUMS.txt"
    assert release_assets.label("PaperPull-1.2.2.zip", "1.2.3") == "PaperPull-1.2.2.zip", \
        "another version's file is not taken for this one's"


def test_the_notes_end_with_downloads_once():
    notes = "Release 1.2.3\n\nWhat changed.\n"
    once = release_assets.with_downloads(notes, "1.2.3")
    assert once.startswith(notes.rstrip("\n")) and once.count("## Downloads") == 1
    assert release_assets.with_downloads(once, "1.2.3") == once
    for name in ("PaperPull-1.2.3-setup.exe", "PaperPull-1.2.3.zip",
                 "PaperPull-1.2.3-arm64.dmg", "PaperPull-1.2.3-x86_64.dmg",
                 "PaperPull-Server-1.2.3.zip"):
        assert "`%s`" % name in once, name


def test_what_it_writes_keeps_the_house_punctuation():
    text = release_assets.downloads_section("1.2.3") + release_assets.server_readme("1.2.3")
    assert "—" not in text and ";" not in text


def test_the_release_files_come_in_the_downloads_order_with_the_dmgs_together():
    files = release_assets.release_files("1.2.3")
    assert files == ["PaperPull-1.2.3-setup.exe", "PaperPull-1.2.3.zip",
                     "PaperPull-1.2.3-arm64.dmg", "PaperPull-1.2.3-x86_64.dmg",
                     "paperpull_1.2.3_amd64.deb", "SHA256SUMS-ubuntu.txt",
                     "PaperPull-Server-1.2.3.zip"]
    section = release_assets.downloads_section("1.2.3")
    assert [section.index("`%s`" % n) for n in files] == \
        sorted(section.index("`%s`" % n) for n in files), "the Assets list and the notes agree"
    for name in files:
        assert release_assets.label(name, "1.2.3") != name, "%s has no label" % name


def _folder_with(tmp_path, names):
    folder = tmp_path / "flat"
    folder.mkdir(parents=True)
    for name in names:
        (folder / name).write_bytes(b"x")
    return folder


def test_a_release_missing_any_file_is_refused_by_name(tmp_path, capsys):
    """Before this check, a run whose Intel dmg artifact never came down
    made a release without it, its Downloads line pointing at nothing. Now
    each missing file is named in the refusal, and nothing is listed."""
    every = release_assets.release_files("1.2.3")
    for gone in every:
        folder = _folder_with(tmp_path / gone, [n for n in every if n != gone])
        assert release_assets.missing_files("1.2.3", folder) == [gone]
        assert release_assets.main(["assets", "1.2.3", str(folder)]) == 1
        out, err = capsys.readouterr()
        assert out == "" and gone in err and "Nothing was published" in err


def test_a_whole_release_lists_its_files_in_order(tmp_path, capsys):
    every = release_assets.release_files("1.2.3")
    folder = _folder_with(tmp_path, list(reversed(every)) + ["PaperPull-1.2.2.zip"])
    assert release_assets.missing_files("1.2.3", folder) == []
    assert release_assets.main(["assets", "1.2.3", str(folder)]) == 0
    assert capsys.readouterr().out.split() == every, "only this version's files, in order"


def test_release_sh_uploads_the_named_files_only_after_the_check():
    """release.sh takes the list of files from the check, after the server
    kit is made and before anything is published, rather than whatever is
    in the folder. And a checksum list whose last file is missing no longer
    ends the script without a word, since the check says what is missing."""
    script = (REPO / "tools" / "release.sh").read_text(encoding="utf-8")
    kit = script.index('"$ASSETS_PY" kit')
    check = script.index('"$ASSETS_PY" assets')
    publish = script.index('"$GH" release create')
    assert kit < check < publish
    assert 'for f in "$WORK/flat"/*' not in script
    assert '[ -f "$n" ] && echo' not in script


def test_release_sh_labels_every_asset_and_adds_the_server_kit_and_downloads():
    script = (REPO / "tools" / "release.sh").read_text(encoding="utf-8")
    assert 'ASSETS_PY="$(pypath "$HERE/tools/release_assets.py")"' in script
    for call in ('"$ASSETS_PY" kit', '"$ASSETS_PY" label', '"$ASSETS_PY" notes'):
        assert call in script, call
    assert '#$label"' in script, "each asset goes up with its label"
    assert '--notes-file "$(winpath "$WORK/notes.md")"' in script, \
        "the release is made from the notes with Downloads at their end"


def test_a_suffixed_prerelease_ships_mac_and_server_only():
    """Windows is signed for plain N.N.N versions alone, so a prerelease
    such as 0.31.0-kroger.1 neither carries nor names a Windows file."""
    v = "0.31.0-kroger.1"
    assert not release_assets.windows_ships(v) and release_assets.windows_ships("0.31.0")
    assert release_assets.release_files(v) == ["PaperPull-%s-arm64.dmg" % v, "PaperPull-%s-x86_64.dmg" % v,
                                               release_assets.server_kit_name(v)]
    section = release_assets.downloads_section(v)
    assert "Windows" not in section and "- **Mac**" in section and "- **PaperPull Server**" in section
    assert "- **Windows**" in release_assets.downloads_section("0.31.0")
    assert release_assets.release_files("0.31.0")[:2] == ["PaperPull-0.31.0-setup.exe", "PaperPull-0.31.0.zip"]


def test_a_suffixed_prereleases_own_downloads_section_may_not_name_windows():
    v = "0.31.0-kroger.1"
    mine = "Notes.\n\n## Downloads\n\n- **Mac**, x\n- **Server**, PaperPull-Server-%s.zip\n" % v
    assert release_assets.with_downloads(mine, v) == mine
    for line in ("- **Windows**, PaperPull-%s-setup.exe" % v, "- the zip, PaperPull-%s.zip" % v):
        with pytest.raises(ValueError, match="ships no Windows files"):
            release_assets.with_downloads(mine + line + "\n", v)
    later = mine + "\n## Known issues\n\n- **Windows** users of 0.30 should update first.\n"
    assert release_assets.with_downloads(later, v) == later, "only the Downloads section counts"
    regular = release_assets.downloads_section("0.31.0")
    assert "- **Windows" in release_assets.with_downloads(regular, "0.31.0")


def test_only_the_downloads_heading_itself_starts_the_section():
    v = "0.31.0-kroger.1"
    notes = ("Notes. The files are under ## Downloads below.\n\n## Downloads\n\n- **Mac**, x\n"
             "- **Windows**, PaperPull-%s-setup.exe\n" % v)
    with pytest.raises(ValueError, match="ships no Windows files"):
        release_assets.with_downloads(notes, v)
    inline_only = "Notes. See ## Downloads, coming.\n"
    assert release_assets.with_downloads(inline_only, "0.31.0").count("## Downloads\n") == 1


def test_ubuntu_downloads_must_name_the_right_package_and_instructions():
    notes = release_assets.downloads_section("1.2.3")
    assert release_assets.with_downloads(notes, "1.2.3") == notes
    for bad in (notes.replace("_amd64", "_arm64"), notes.replace("1.2.3_amd64", "1.2.4_amd64"),
                notes.replace("Google Chrome stable", "Firefox"),
                notes.replace("SHA256SUMS-ubuntu.txt", "checksums")):
        with pytest.raises(ValueError, match="expected Ubuntu"):
            release_assets.with_downloads(bad, "1.2.3")
    with pytest.raises(ValueError, match="no Ubuntu package"):
        release_assets.with_downloads(notes, "1.2.3-beta.1")
