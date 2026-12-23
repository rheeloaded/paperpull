"""Build a tiny Ubuntu payload with invented files and inspect the result."""
import gzip
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Ubuntu package checks need Linux")

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "packaging"))
import build_ubuntu as build


def test_ubuntu_debian_version_mapping_and_order():
    ordered = ["0.29.1", "0.30.0-github.1", "0.30.0-kroger.9", "0.30.0-kroger.10",
               "0.30.0", "0.81.9", "0.81.10"]
    versions = list(map(build.deb_version, ordered))
    assert versions == ["0.29.1-1", "0.30.0~github.1-1", "0.30.0~kroger.9-1",
                        "0.30.0~kroger.10-1", "0.30.0-1", "0.81.9-1", "0.81.10-1"]
    if shutil.which("dpkg"):
        for left, right in zip(versions, versions[1:]):
            subprocess.run(["dpkg", "--compare-versions", left, "lt", right], check=True)
    for invalid in ("01.2.3", "1.2", "1.2.3+k", "1.2.3-Beta.1", "1.2.3-test.01"):
        with pytest.raises(ValueError):
            build.deb_version(invalid)


def test_ubuntu_payload_and_control(tmp_path, monkeypatch):
    selected = ["VERSION", "gui/app.py", "gui/static/index.html", "apps/chase/chase_docs.py",
                "apps/chase/config.example.json", "apps/chase/tests/test_public.py",
                "apps/chase/run_chase.command", "tools/migrate.py", "tools/windows_sign.py", *build.DOCS]
    monkeypatch.setattr(build, "tracked_files", lambda: selected)
    stage = tmp_path / "stage"
    app = build.code(stage)
    assert app == stage / "usr/lib/paperpull"
    assert (app / "ubuntu-deb").is_file()
    assert (app / "templates/apps/chase/config.example.json").is_file()
    assert not (app / "templates/apps/chase/config.json").exists()
    assert not (app / "apps").exists()
    assert (app / "gui/static/index.html").is_file()
    assert (app / "tools/migrate.py").is_file()
    assert not (app / "tools/windows_sign.py").exists()
    assert not list(app.rglob("*.command"))
    assert not list(app.rglob("test_public.py"))
    assert (app / "paperpull.ico").is_file()
    launch = (stage / "usr/bin/paperpull").read_text()
    assert "exec /usr/lib/paperpull/python/bin/python3 gui/ubuntu_host.py" in launch
    assert "PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1" in launch
    desktop = stage / "usr/share/applications/net.paperpull.PaperPull.desktop"
    assert {"Name=PaperPull", "Exec=/usr/bin/paperpull", "Terminal=false",
            "Icon=net.paperpull.PaperPull", "Categories=Office;Finance;"} <= set(desktop.read_text().splitlines())
    if shutil.which("desktop-file-validate"):
        subprocess.run(["desktop-file-validate", desktop], check=True)
    icon = stage / "usr/share/icons/hicolor/256x256/apps/net.paperpull.PaperPull.png"
    assert struct.unpack("!II", icon.read_bytes()[16:24]) == (256, 256)
    build.put(app / "python/lib/example.dist-info/licenses/LICENSE.txt", "test license")
    build.put(app / "python/lib/example.dist-info/licenses/BUILD_LICENSES/example.txt", "native license")
    build.notices(stage, app, "1.2.3", 1_700_000_000, "a" * 40)
    doc = stage / "usr/share/doc/paperpull"
    assert all((doc / name).is_file() for name in build.DOCS)
    assert "test license" == (doc / "licenses/lib/example.dist-info/licenses/LICENSE.txt").read_text()
    assert (doc / "licenses/lib/example.dist-info/licenses/BUILD_LICENSES/example.txt").read_text() == "native license"
    assert b"paperpull (1.2.3-1) noble" in gzip.decompress((doc / "changelog.Debian.gz").read_bytes())
    control = build.control(stage, "1.2.3", "libc6 (>= 2.38), libx11-6")
    assert control == {
        "Package": "paperpull", "Version": "1.2.3-1", "Architecture": "amd64",
        "Maintainer": "PaperPull <support@paperpull.net>", "Section": "utils", "Priority": "optional",
        "Homepage": "https://github.com/rheeloaded/paperpull", "Depends": control["Depends"],
        "Installed-Size": control["Installed-Size"],
    }
    assert set(control["Depends"].split(", ")) == {
        "libc6 (>= 2.38)", "libx11-6", "ca-certificates", "xdg-utils", "xdg-user-dirs",
        "zenity", "procps", "libgcc-s1", "libstdc++6"}
    build.normalize(stage, 1_700_000_000)
    build.audit(stage)
    assert int((app / "VERSION").stat().st_mtime) == 1_700_000_000
    assert int(control["Installed-Size"]) > 0
    assert {p.name for p in (stage / "DEBIAN").iterdir()} == {"control"}
    if shutil.which("dpkg-deb"):
        deb = tmp_path / "paperpull_1.2.3_amd64.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", stage, deb], check=True)
        contents = subprocess.check_output(["dpkg-deb", "--contents", deb], text=True)
        assert all("root/root" in line for line in contents.splitlines())
        launcher = next(line for line in contents.splitlines() if line.endswith("/usr/bin/paperpull"))
        assert launcher.startswith("-rwxr-xr-x")
        for field, val in control.items():
            assert subprocess.check_output(["dpkg-deb", "--field", deb, field], text=True).strip() == val


@pytest.mark.parametrize("rel", ["config.extra.json", "config.json.save", "progress.json.backup",
                                "browser-profile/Cookies", "Logs/debug.txt", "account-names.json",
                                "Download.pdf", "readings.csv", "history.ppz", "DEBIAN/postinst"])
def test_ubuntu_payload_refuses_private_paths_without_naming_them(tmp_path, rel):
    build.put(tmp_path / rel, "invented")
    build.normalize(tmp_path, 1_700_000_000)
    with pytest.raises(ValueError, match="private or forbidden") as stopped:
        build.audit(tmp_path)
    assert rel not in str(stopped.value)


def test_ubuntu_builder_stops_before_using_an_unpinned_runtime_or_missing_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "PBS_SHA256", "UNPINNED")
    monkeypatch.setattr(build, "LOCK", tmp_path / "absent")
    assert build.main(["--dry-run"]) == 1
    assert build.main([]) == 1


def test_ubuntu_resolves_system_dependencies_from_staged_elf(tmp_path, monkeypatch):
    if not shutil.which("dpkg-shlibdeps") or shutil.which("dpkg") is None:
        pytest.skip("dpkg-dev is needed to inspect an ELF dependency")
    stage = (tmp_path / "debian/paperpull").resolve()
    executable = stage / "usr/lib/paperpull/python/bin/python3"
    build.copy(Path("/usr/bin/true"), executable, 0o755)
    if subprocess.run(["dpkg-query", "-W", "libc6"], capture_output=True).returncode:
        # Some build sandboxes expose the binaries without the host's dpkg database.
        admin = tmp_path / "dpkg"
        build.put(admin / "info/format", "1\n")
        build.put(admin / "status", "Package: libc6\nStatus: install ok installed\n"
                  "Architecture: amd64\nMulti-Arch: same\nVersion: 2.39-1\n"
                  "Maintainer: Test <test@example.invalid>\nDescription: Invented package record\n")
        build.put(admin / "info/libc6:amd64.list",
                  "/lib/x86_64-linux-gnu/libc.so.6\n/usr/lib/x86_64-linux-gnu/libc.so.6\n"
                  "/lib64/ld-linux-x86-64.so.2\n/usr/lib64/ld-linux-x86-64.so.2\n")
        build.put(admin / "info/libc6:amd64.shlibs", "libc 6 libc6 (>= 2.39)\n"
                  "ld-linux-x86-64 2 libc6 (>= 2.39)\n")
        original = build.command
        monkeypatch.setattr(build, "command", lambda cmd, *args, **kw:
                            original(cmd, f"--admindir={admin}", *args, **kw))
    assert "libc6 (>= " in build.libraries(stage, tmp_path)


def test_ubuntu_payload_writes_overrides_only_for_the_bundled_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "tracked_files", lambda: [])
    build.code(tmp_path)
    overrides = tmp_path / "usr/share/lintian/overrides/paperpull"
    tags = set()
    for line in overrides.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(r"([a-z0-9-]+) (?:\* )?\[(usr/lib/paperpull/python/[^\[\]\s]+)\]", line)
        assert match, line
        tag, path = match.groups()
        assert ".." not in Path(path).parts
        if tag == "missing-dep-for-interpreter":
            assert path == "usr/lib/paperpull/python/lib/python3.12/site-packages/playwright/driver/package/cli.js"
        tags.add(tag)
    assert tags == {"unstripped-binary-or-object", "shared-library-is-executable", "embedded-library",
                    "python3-script-but-no-python3-dep", "shell-script-fails-syntax-check",
                    "missing-dep-for-interpreter"}


def test_ubuntu_prunes_unused_tcl_and_tk(tmp_path):
    removed = ["lib/libtcl9.0.so", "lib/libtcl9tk9.0.so", "lib/libtk9.0.so",
               "lib/tcl9.0/history.tcl", "lib/tk9.0/tk.tcl",
               "lib/python3.12/lib-dynload/_tkinter.cpython-312-x86_64-linux-gnu.so"]
    retained = ["bin/python3", "lib/libpython3.12.so.1.0",
                "lib/python3.12/lib-dynload/_ssl.cpython-312-x86_64-linux-gnu.so"]
    for rel in removed + retained:
        build.put(tmp_path / rel, b"invented")
    link = tmp_path / "lib/libtcl.so"
    link.symlink_to("libtcl9.0.so")
    build.prune(tmp_path)
    assert not any((tmp_path / rel).exists() for rel in removed)
    assert not (tmp_path / "lib/tcl9.0").exists()
    assert not (tmp_path / "lib/tk9.0").exists()
    assert not link.is_symlink()
    assert all((tmp_path / rel).read_bytes() == b"invented" for rel in retained)


def test_ubuntu_payload_keeps_the_runtime_module_named_like_a_browser_file(tmp_path):
    build.put(tmp_path / "usr/lib/paperpull/python/lib/python3.12/http/cookies.py", "invented")
    build.normalize(tmp_path, 1_700_000_000)
    build.audit(tmp_path)


@pytest.mark.parametrize("rel", ["usr/lib/paperpull/python/lib/History",
                                "usr/lib/paperpull/python/lib/cookies.json",
                                "usr/lib/paperpull/python/lib/tcl9.0/history.tcl",
                                "usr/lib/paperpull/gui/cookies.py"])
def test_ubuntu_payload_still_refuses_browser_files_beside_the_runtime(tmp_path, rel):
    build.put(tmp_path / rel, "invented")
    build.normalize(tmp_path, 1_700_000_000)
    with pytest.raises(ValueError, match="private or forbidden"):
        build.audit(tmp_path)


def _stub_runtime(tmp_path, monkeypatch, stub_needs, main_needs):
    stage = (tmp_path / "debian/paperpull").resolve()
    lib = stage / "usr/lib/paperpull/python/lib"
    main, stub = lib / "libpython3.12.so.1.0", lib / "libpython3.so"
    build.put(main, "invented")
    build.put(stub, "invented")
    needs = {main: main_needs, stub: stub_needs}
    monkeypatch.setattr(build, "needed", lambda path: needs[path])
    return stage, main, stub


def test_ubuntu_leaves_out_a_stub_whose_origin_link_stays_in_the_package(tmp_path, monkeypatch):
    stage, main, stub = _stub_runtime(
        tmp_path, monkeypatch, ["$ORIGIN/../lib/libpython3.12.so.1.0", "libc.so.6"],
        ["libc.so.6", "libm.so.6"])
    assert build.analyzable(stage, [main, stub]) == [main]


@pytest.mark.parametrize("stub_needs", [["$ORIGIN/../../../../../../usr/lib/libssl.so.3"],
                                        ["$ORIGIN/../lib/libpython3.12.so.1.0", "libssl.so.3"]])
def test_ubuntu_refuses_a_stub_that_would_hide_a_dependency(tmp_path, monkeypatch, stub_needs):
    stage, main, stub = _stub_runtime(tmp_path, monkeypatch, stub_needs, ["libc.so.6"])
    with pytest.raises(ValueError):
        build.analyzable(stage, [main, stub])
