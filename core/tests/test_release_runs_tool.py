"""tools/release.sh publishes only what the tag's own commit built and
passed. It waits for a Tests run of that commit, takes the package runs
built from the tag at that commit, and reads each run's commit again before
downloading a file from it.

It waited only for the two package runs, found by the tag's name alone, so
a commit whose Tests run was red could be published once its packages
built, and a tag pushed again from another commit could hand over an older
run's files.
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tools"))

import release_runs  # noqa: E402

SHA = "a" * 40
OTHER = "b" * 40
TAG = "v9.9.9"


def run(id, name, sha=SHA, branch=TAG, event="push", status="completed", conclusion="success"):
    return {"databaseId": id, "name": name, "headSha": sha, "headBranch": branch,
            "event": event, "status": status, "conclusion": conclusion}


# -- which run -------------------------------------------------------------------

def test_a_passed_run_of_the_tags_commit_is_taken():
    for name in ("Tests", "Windows package", "macOS package"):
        assert release_runs.pick([run(7, name)], name, SHA, TAG) == ("take", "7")


def test_a_run_of_any_other_commit_is_never_taken():
    """Even the newest and a passed one, the case of a tag pushed again."""
    runs = [run(9, "Windows package", sha=OTHER), run(8, "Windows package", conclusion="failure")]
    assert release_runs.pick(runs, "Windows package", SHA, TAG)[0] == "stop"
    runs = [run(9, "Tests", sha=OTHER, branch="main")]
    assert release_runs.pick(runs, "Tests", SHA, TAG)[0] == "stop"


def test_a_package_run_must_be_the_build_of_the_tag():
    runs = [run(5, "macOS package", branch="main")]
    assert release_runs.pick(runs, "macOS package", SHA, TAG)[0] == "stop"


def test_tests_on_main_or_on_the_tag_count_and_a_pull_requests_do_not():
    assert release_runs.pick([run(3, "Tests", branch="main")], "Tests", SHA, TAG) == ("take", "3")
    pr = [run(4, "Tests", branch="some-branch", event="pull_request")]
    assert release_runs.pick(pr, "Tests", SHA, TAG)[0] == "stop"


def test_a_red_tests_run_stops_the_release_and_says_so():
    runs = [run(6, "Tests", conclusion="failure"), run(5, "Tests", branch="main", conclusion="cancelled")]
    verdict, said = release_runs.pick(runs, "Tests", SHA, TAG)
    assert verdict == "stop" and "6 failure" in said and "5 cancelled" in said


def test_a_run_still_going_is_waited_for_unless_one_already_passed():
    going = [run(6, "Tests", status="in_progress", conclusion=None)]
    assert release_runs.pick(going, "Tests", SHA, TAG)[0] == "wait"
    failed_then_rerun = [run(6, "Tests", status="queued", conclusion=None),
                         run(5, "Tests", branch="main", conclusion="failure")]
    assert release_runs.pick(failed_then_rerun, "Tests", SHA, TAG)[0] == "wait"
    passed = going + [run(5, "Tests", branch="main")]
    assert release_runs.pick(passed, "Tests", SHA, TAG) == ("take", "5")


def test_another_workflow_is_never_taken_for_one_of_these():
    runs = [run(2, "Server image")]
    assert release_runs.pick(runs, "Tests", SHA, TAG)[0] == "stop"
    assert release_runs.pick(runs, "Server image", SHA, TAG)[0] == "stop"


def test_the_command_reads_gh_s_list_and_answers_on_standard_output(capsys, monkeypatch):
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps([run(11, "Tests")])))
    assert release_runs.main(["pick", "Tests", SHA, TAG]) == 0
    assert capsys.readouterr().out.strip() == "11"
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))
    assert release_runs.main(["pick", "Tests", SHA, TAG]) == 1
    monkeypatch.setattr(sys, "stdin", io.StringIO("[]"))
    assert release_runs.main(["pick", "Tests", SHA, TAG]) == 1
    assert "no Tests run" in capsys.readouterr().err


# -- release.sh with a stand-in gh -------------------------------------------------

FAKE_GH = r'''
import hashlib, json, os, sys
from pathlib import Path
scene = json.load(open(os.environ["FAKE_GH_SCENE"], encoding="utf-8"))
with open(os.environ["FAKE_GH_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    sys.exit(0)
state = Path(os.environ["FAKE_GH_LOG"]).with_suffix(".release.json")
if args[0] == "api":
    if args[1].endswith("/artifacts"):
        print(scene.get("ubuntu_artifact", "PaperPull-ubuntu-amd64"))
    elif args[1].endswith("/actions/runs/400"):
        print(scene["tag_sha"], "v9.9.9 push completed success 1")
    elif args[1].endswith("/releases/55"):
        print(state.read_text())
    else:
        print(scene["github_tag_sha"])
    sys.exit(0)
if args[:2] == ["release", "create"]:
    assert "--draft" in args
    assets = []
    for value in args:
        if "#" in value:
            path = Path(value.split("#", 1)[0])
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if scene.get("bad_upload") and path.name.endswith(".deb"):
                digest = "0" * 64
            assets.append({"name": path.name, "digest": "sha256:" + digest, "state": "uploaded"})
    state.write_text(json.dumps({"tag_name": args[2], "draft": True, "assets": assets}))
    sys.exit(0)
if args[:2] == ["release", "view"]:
    if not state.exists():
        sys.exit(1)
    if "apiUrl" in args:
        print("https://api.github.com/repos/example/example/releases/55")
    else:
        print(state.read_text())
    sys.exit(0)
if args[:2] == ["release", "edit"]:
    release = json.loads(state.read_text())
    release["draft"] = False
    state.write_text(json.dumps(release))
    sys.exit(0)
if args[:2] == ["run", "list"]:
    name = args[args.index("--workflow") + 1]
    for path, text in scene.get("meanwhile", {}).items():
        open(path, "w").write(text)
    if name in scene.get("list_fails", []):
        sys.exit(4)
    print(json.dumps(scene["runs"].get(name, [])))
    sys.exit(0)
if args[:2] == ["run", "view"]:
    print(scene["view"].get(args[2], scene["tag_sha"]))
    sys.exit(0)
if args[:2] == ["run", "download"]:
    folder = args[args.index("-D") + 1]
    if "--name" not in args:
        folder = os.path.join(folder, "artifact")
    os.makedirs(folder, exist_ok=True)
    if "--name" not in args:
        open(os.path.join(folder, "downloaded.txt"), "w").write(args[2])
    for name, text in scene.get("artifacts", {}).get(args[2], {}).items():
        with open(os.path.join(folder, name), "w", newline="") as f:
            f.write(text)
    sys.exit(0)
sys.exit(9)
'''


def _bash():
    if os.name == "nt":
        git_bash = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "bin" / "bash.exe"
        return str(git_bash) if git_bash.is_file() else None
    return shutil.which("bash")


needs_bash = pytest.mark.skipif(_bash() is None or shutil.which("git") is None,
                                reason="needs Git's bash and git")


def _checkout(tmp_path: Path, record: bool = True, server: bool = False) -> tuple[Path, str]:
    """A checkout holding the release tools, its notes and an annotated
    tag, and the Windows signing record of the tag's commit unless not."""
    root = tmp_path / "checkout"
    (root / "tools").mkdir(parents=True)
    for name in ("release.sh", "release_runs.py", "release_assets.py", "windows_sign.py", "authenticode.py"):
        shutil.copy2(REPO / "tools" / name, root / "tools" / name)
    (root / ".release").mkdir()
    (root / ".release" / "notes-9.9.9.md").write_text("notes\n", encoding="utf-8")
    (root / "packaging").mkdir()
    (root / "packaging/requirements-linux-x86_64.txt").write_bytes(b"test wheel lock")
    if server:
        (root / "server").mkdir()
        for name in ("compose.yaml", "compose.https.yaml", "Caddyfile", "seccomp-chrome.json"):
            (root / "server" / name).write_bytes(b"test")
    git = ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "release"], check=True)
    subprocess.run([*git, "tag", "-a", TAG, "-m", TAG], check=True)
    sha = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True,
                         check=True).stdout.strip()
    if record:
        signing_record(root / ".release" / "windows-signing" / "9.9.9" / "final", "9.9.9", sha)
    return root, sha


def signing_record(final: Path, version: str, commit: str) -> None:
    """What tools/windows_sign.py leaves for a release, with the signing
    PC's pin in the checkout, as test_windows_signing makes them."""
    # Imported here, since it imports this. Its keys are shared however
    # many times it is loaded.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import test_windows_signing as ws
    ws._record(final, version=version, commit=commit)
    ws.agent_dir(final.parents[3] / "packaging" / "windows_signing")


def _release(tmp_path, scene_for, record=True, args=("9.9.9",), server=False):
    root, sha = _checkout(tmp_path, record, server=server)
    scene = scene_for(sha)
    scene.setdefault("github_tag_sha", sha)
    scene.setdefault("view", {})
    scene["tag_sha"] = sha
    (tmp_path / "scene.json").write_text(json.dumps(scene), encoding="utf-8")
    (tmp_path / "fake_gh.py").write_text(FAKE_GH, encoding="utf-8")
    py = sys.executable.replace("\\", "/")
    gh = tmp_path / "gh"
    gh.write_text('#!/usr/bin/env bash\nexec "%s" "%s" "$@"\n'
                  % (py, str(tmp_path / "fake_gh.py").replace("\\", "/")), encoding="utf-8", newline="\n")
    gh.chmod(0o755)
    env = dict(os.environ, GH=str(gh).replace("\\", "/"), PY=py,
               FAKE_GH_SCENE=str(tmp_path / "scene.json"), FAKE_GH_LOG=str(tmp_path / "gh.log"))
    done = subprocess.run([_bash(), str(root / "tools" / "release.sh"), *args], cwd=str(root),
                          env=env, capture_output=True, text=True, timeout=120)
    log = tmp_path / "gh.log"
    calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    return done, calls, sha


def _downloads(calls):
    return [c[2] for c in calls if c[:2] == ["run", "download"]]


def _good(sha, **over):
    runs = {"Tests": [run(100, "Tests", sha=sha, branch="main")],
            "Windows package": [run(200, "Windows package", sha=sha)],
            "macOS package": [run(300, "macOS package", sha=sha)],
            "Ubuntu package": [run(400, "Ubuntu package", sha=sha)]}
    # Windows comes from the signing record, never from its package run,
    # which is listed here only to show it is never taken.
    runs.update(over)
    return {"runs": runs, "artifacts": {"300": mac_files(), "400": ubuntu_files(sha)}}


def ubuntu_files(sha):
    name = "paperpull_9.9.9_amd64.deb"
    data = "an invented package"
    checksum = hashlib.sha256(data.encode()).hexdigest()
    record = {
        "file": name, "sha256": checksum, "commit": sha, "tag": TAG,
        "workflow_run": "400", "workflow_attempt": "1", "builder_image": "ubuntu24/test",
        "python": "3.12.16", "python_sha256": "b" * 64,
        "python_archive": "python-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz",
        "lock_sha256": hashlib.sha256(b"test wheel lock").hexdigest(),
        "control": {"Package": "paperpull", "Version": "9.9.9-1", "Architecture": "amd64",
                    "Maintainer": "PaperPull <support@paperpull.net>", "Section": "utils",
                    "Priority": "optional", "Homepage": "https://github.com/rheeloaded/paperpull",
                    "Installed-Size": "8", "Depends": "libc6"}
    }
    return {name: data, "SHA256SUMS.txt": f"{checksum}  {name}\n", "provenance.json": json.dumps(record)}



def mac_files(sums=True):
    """The Mac run's two disk images, with its own list of their checksums."""
    dmgs = {"PaperPull-9.9.9-%s.dmg" % arch: "a %s disk image" % arch for arch in ("arm64", "x86_64")}
    if sums:
        dmgs["SHA256SUMS.txt"] = "".join("%s  %s\r\n" % (hashlib.sha256(text.encode()).hexdigest(), name)
                                         for name, text in sorted(dmgs.items()))
    return dmgs


@needs_bash
def test_release_sh_takes_each_run_for_the_tags_commit(tmp_path):
    done, calls, sha = _release(tmp_path, _good)
    assert _downloads(calls) == ["300", "400"], done.stderr
    lists = [c for c in calls if c[:2] == ["run", "list"]]
    assert [c[c.index("--workflow") + 1] for c in lists] == ["Tests", "macOS package", "Ubuntu package"]
    assert all(c[c.index("--commit") + 1] == sha for c in lists)
    # Each run's commit is read again by its id before its files come down.
    views = [c[2] for c in calls if c[:2] == ["run", "view"]]
    assert views == ["100", "300", "400"]
    assert not any(c[:2] == ["release", "create"] for c in calls)
    assert "PaperPull-9.9.9-arm64.dmg: OK" in done.stdout and "PaperPull-9.9.9-setup.exe: OK" in done.stdout
    # The stand-in checkout holds no server files to put beside the
    # packages, so it stops there, unpublished.
    assert done.returncode != 0 and "v9.9.9:server" in done.stderr


@needs_bash
def test_release_sh_checks_each_platform_against_its_own_checksums(tmp_path):
    """The Windows list in the signing record never stands for the Mac
    files, so Mac files without a list of their own stop the release."""
    def scene(sha):
        s = _good(sha)
        s["artifacts"]["300"] = mac_files(sums=False)
        return s
    done, calls, _ = _release(tmp_path, scene)
    assert done.returncode == 1, done.stderr
    assert "has no checksum from the macOS package run's own SHA256SUMS.txt" in done.stderr
    assert not any(c[0] == "release" for c in calls)

    def wrong(sha):
        s = _good(sha)
        files = mac_files()
        files["PaperPull-9.9.9-arm64.dmg"] = "another disk image"
        s["artifacts"]["300"] = files
        return s
    done, calls, _ = _release(tmp_path / "wrong", wrong)
    assert done.returncode == 1 and "do not match its checksums" in done.stderr


@needs_bash
def test_release_sh_downloads_nothing_from_a_commit_whose_tests_failed(tmp_path):
    done, calls, _ = _release(tmp_path, lambda sha: _good(
        sha, Tests=[run(100, "Tests", sha=sha, conclusion="failure")]))
    assert done.returncode == 1
    assert "no Tests run" in done.stderr and "100 failure" in done.stderr
    assert _downloads(calls) == [] and not any(c[0] == "release" for c in calls)


@needs_bash
def test_release_sh_takes_no_package_run_built_from_another_commit(tmp_path):
    done, calls, _ = _release(tmp_path, lambda sha: _good(
        sha, **{"macOS package": [run(300, "macOS package", sha=OTHER)]}))
    assert done.returncode == 1 and "no macOS package run" in done.stderr
    assert _downloads(calls) == []


@needs_bash
def test_release_sh_reads_the_run_s_commit_again_before_its_files(tmp_path):
    """The list said this commit, and the run itself says another."""
    def scene(sha):
        s = _good(sha)
        s["view"] = {"300": OTHER}
        return s
    done, calls, _ = _release(tmp_path, scene)
    assert done.returncode == 1 and "macOS package run 300 is for " + OTHER in done.stderr
    assert _downloads(calls) == [], "the Mac run's files never came down"


@needs_bash
def test_release_sh_without_a_signing_record_publishes_nothing_and_never_takes_the_unsigned_run(tmp_path):
    done, calls, _ = _release(tmp_path, _good, record=False)
    assert done.returncode == 1
    assert "no Windows signing record" in done.stderr and "nothing was published" in done.stderr
    assert "windows_sign.py sign 9.9.9" in done.stderr
    assert not any(c[:2] == ["run", "list"] for c in calls), "no run was looked at"
    assert _downloads(calls) == [] and not any(c[0] == "release" for c in calls)


@needs_bash
def test_release_sh_refuses_a_suffixed_version_not_called_a_prerelease(tmp_path):
    """It would go out with no Windows files as a stable release, and move
    the Server image's latest tag with it."""
    done, calls, _ = _release(tmp_path, _good, args=("9.9.9-kroger.1",))
    assert done.returncode == 2, done.stderr
    assert "Run it again with --prerelease" in done.stderr and "Nothing was published" in done.stderr
    assert calls == [], "nothing was asked of GitHub"
    done, _, _ = _release(tmp_path / "asked", _good, args=("9.9.9-kroger.1", "--prerelease"))
    assert "--prerelease" not in done.stderr, done.stderr


@needs_bash
def test_release_sh_says_so_when_gh_cannot_list_the_runs(tmp_path):
    """Not "no Tests run", which would send a person looking for a run
    that is there."""
    done, calls, _ = _release(tmp_path, lambda sha: dict(_good(sha), list_fails=["Tests"]))
    assert done.returncode == 1 and "gh could not list the Tests runs" in done.stderr
    assert "no Tests run" not in done.stderr
    assert _downloads(calls) == []


@needs_bash
def test_release_sh_stops_when_github_s_tag_names_another_commit(tmp_path):
    done, calls, _ = _release(tmp_path, lambda sha: dict(_good(sha), github_tag_sha=OTHER))
    assert done.returncode == 1 and "on GitHub" in done.stderr
    assert not any(c[:2] == ["run", "list"] for c in calls)


@needs_bash
@pytest.mark.parametrize("fault", ["missing run", "wrong tag", "expired", "missing package",
                                  "wrong digest", "duplicate", "wrong control", "wrong attempt"])
def test_a_stable_release_refuses_an_unverified_ubuntu_package(tmp_path, fault):
    def scene(sha):
        s = _good(sha)
        files = s["artifacts"]["400"]
        if fault == "missing run":
            s["runs"]["Ubuntu package"] = []
        elif fault == "wrong tag":
            s["runs"]["Ubuntu package"][0]["headBranch"] = "v9.9.8"
        elif fault == "expired":
            s["ubuntu_artifact"] = ""
        elif fault == "missing package":
            files.pop("paperpull_9.9.9_amd64.deb")
        elif fault == "wrong digest":
            files["paperpull_9.9.9_amd64.deb"] = "different"
        elif fault == "duplicate":
            files["paperpull_another_amd64.deb"] = "different"
        else:
            record = json.loads(files["provenance.json"])
            if fault == "wrong control":
                record["control"]["Architecture"] = "arm64"
            else:
                record["workflow_attempt"] = "2"
            files["provenance.json"] = json.dumps(record)
        return s
    done, calls, _ = _release(tmp_path, scene, server=True)
    assert done.returncode != 0 and "Ubuntu" in done.stderr, done.stderr
    assert not any(c[:2] == ["release", "create"] for c in calls)


@needs_bash
def test_a_stable_release_checks_the_draft_before_publishing(tmp_path):
    done, calls, _ = _release(tmp_path, _good, server=True)
    assert done.returncode == 0, done.stderr
    create = next(c for c in calls if c[:2] == ["release", "create"])
    assert "--draft" in create
    assert any("paperpull_9.9.9_amd64.deb#Ubuntu 24.04 LTS amd64" in arg for arg in create)
    assert any("SHA256SUMS-ubuntu.txt#Ubuntu SHA-256 checksum" in arg for arg in create)
    checked = [i for i, c in enumerate(calls) if c == ["api", "repos/example/example/releases/55"]]
    edit = next(i for i, c in enumerate(calls) if c[:2] == ["release", "edit"])
    assert checked[0] < edit < checked[1]


@needs_bash
def test_a_stable_release_with_a_mismatched_upload_stays_a_draft(tmp_path):
    done, calls, _ = _release(tmp_path, lambda sha: dict(_good(sha), bad_upload=True), server=True)
    assert done.returncode != 0 and "does not match the verified build" in done.stderr
    assert any(c[:2] == ["release", "create"] and "--draft" in c for c in calls)
    assert not any(c[:2] == ["release", "edit"] for c in calls)
