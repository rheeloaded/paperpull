"""Build the PaperPull Ubuntu 24.04 LTS amd64 package from its release tag."""
from __future__ import annotations

import argparse
from email.utils import formatdate
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile

from build_windows import (PBS_TAG, PY_VERSION, REPO, check_python_version,
                           fetch, install_locked, tracked_files)
from icons import ico_largest_png

TRIPLE = "x86_64-unknown-linux-gnu"
LOCK = REPO / "packaging" / "requirements-linux-x86_64.txt"
DIST = REPO / "dist" / "ubuntu"
DESKTOP = "net.paperpull.PaperPull"
MAINTAINER = "PaperPull <support@paperpull.net>"
HOMEPAGE = "https://github.com/rheeloaded/paperpull"
# Copy the exact archive's entry from the upstream release SHA256SUMS after
# checking it against the digest shown for the GitHub release asset.
PBS_SHA256 = "ce4f6d0a6cfdb3bed6e44c2f9affd85943c76a42e25ad3a259002f31d6fb8a20"
DECLARE = ("ca-certificates", "xdg-utils", "xdg-user-dirs", "zenity", "procps",
           "libc6", "libgcc-s1", "libstdc++6")
DOCS = ("LICENSE", "LICENSE-MIT", "NOTICE.md", "TRADEMARK.md", "PRIVACY.md", "TERMS.md")
TOOLS = ("status.py", "export_purchases.py", "export_transactions.py", "make_sample.py",
         "add_account.py", "migrate.py")
PRIVATE_DIRS = {"backups", "logs", "diagnostics", "manual review", "reports",
                ".venv", ".git", ".local-browsers", "ms-playwright", "chrome-linux",
                "default", "cookies", "login data"}
PRIVATE_FILES = {"progress.json", "discovery.json", "panel-runs.json", "settings.json",
                 "new-this-run.txt", "local state", "preferences", "history",
                 "login data", "cookies", "cookies-journal", "web data", "plans.json",
                 "last-listing.json", "kaiser-sign-in-resume.json", "ing-accounts.json",
                 "scalable-transactions.json", "account-names.json", "resume-turns.json", "panel-accepted-gaps.json",
                 "panel-checked.json", "panel-done.json", "documents-folders.json",
                 "documents-folders-flat.json", "documents-filed-flat.json", "run-summary.txt"}


def deb_version(version: str) -> str:
    number = r"(?:0|[1-9][0-9]*)"
    if not re.fullmatch(rf"{number}\.{number}\.{number}(?:-[a-z]+\.{number})?", version):
        raise ValueError("Use N.N.N or N.N.N-label.N with canonical numbers.")
    return version.replace("-", "~", 1) + "-1"


def pbs_asset() -> str:
    return f"cpython-{PY_VERSION}+{PBS_TAG}-{TRIPLE}-install_only_stripped.tar.gz"


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def command(*args, cwd=REPO) -> str:
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def runtime_source(path: Path) -> bool:
    """Python's own modules, such as http/cookies.py."""
    return (path.parts[:5] == ("usr", "lib", "paperpull", "python", "lib")
            and path.suffix == ".py")


def private(path: Path) -> bool:
    name = path.name.casefold()
    return (any(part.casefold() in PRIVATE_DIRS or "browser-profile" in part.casefold()
                or part.casefold().startswith(("chromium-", "chromium_headless_shell-"))
                for part in path.parts)
            or (any(name == word or name.startswith(word + ".") for word in PRIVATE_FILES)
                and not runtime_source(path))
            or name.endswith((".pdf", ".csv", ".xlsx", ".xls",
                                  ".ppz", ".log", ".sqlite", ".sqlite3", ".key", ".pyc", ".pyo",
                                  ".json.bak", ".json.orig", ".csv.bak", " (rows waiting).json"))
            or (name.endswith(".pem") and (path.parent.name != "certifi" or name != "cacert.pem"))
            or (name.startswith("config.") and ".json" in name
                and name != "config.example.json"))


def wanted(path: Path) -> bool:
    top = path.parts[0]
    if top == "apps":
        return (len(path.parts) == 3 and path.name != "conftest.py"
                and (path.suffix == ".py" or path.name in
                     {"README.md", "config.example.json", "category_rules.json", "document_rules.json"}))
    if top == "gui":
        return path.parts[1] == "static" or (
            len(path.parts) == 2 and path.name in
            {"app.py", "ubuntu_host.py", "run_result.py", "server_mode.py", "updater.py", "providers.json"})
    if top == "tools":
        return path.name in TOOLS and len(path.parts) == 2
    return len(path.parts) == 1 and path.name in ("VERSION", "paperpull.py", *DOCS)


def put(path: Path, data: str | bytes, mode=0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    path.chmod(mode)


def copy(src: Path, dst: Path, mode=0o644) -> None:
    if src.is_symlink() or not src.is_file():
        raise ValueError("A package source file is not a regular file.")
    put(dst, src.read_bytes(), mode)


def code(stage: Path) -> Path:
    app = stage / "usr/lib/paperpull"
    for rel in map(Path, tracked_files()):
        if rel.parts[0] == "apps" and "tests" not in rel.parts and private(rel):
            raise ValueError("A tracked provider path contains private data.")
        if wanted(rel):
            if private(rel):
                raise ValueError("A package source path contains private data.")
            dst = app / "templates" / rel if rel.parts[0] == "apps" else app / rel
            copy(REPO / rel, dst)
    put(app / "ubuntu-deb", "")
    copy(REPO / "packaging/ubuntu/paperpull", stage / "usr/bin/paperpull", 0o755)
    copy(REPO / f"packaging/ubuntu/{DESKTOP}.desktop", stage / "usr/share/applications" / f"{DESKTOP}.desktop")
    ico = REPO / "packaging/paperpull.ico"
    copy(ico, app / "paperpull.ico")
    put(stage / f"usr/share/icons/hicolor/256x256/apps/{DESKTOP}.png", ico_largest_png(ico))
    put(stage / "usr/share/lintian/overrides/paperpull", """\
# The private python-build-standalone runtime and wheels ship these binaries as built.
unstripped-binary-or-object [usr/lib/paperpull/python/*]

# The private runtime and wheels ship shared libraries with executable permissions.
shared-library-is-executable * [usr/lib/paperpull/python/*.so*]

# python-build-standalone and the wheels bundle their own copies of these libraries.
embedded-library * [usr/lib/paperpull/python/*]

# Standard library scripts run with the private python-build-standalone interpreter.
python3-script-but-no-python3-dep * [usr/lib/paperpull/python/lib/python3.12/*.py]

# cgi.py is a Python module in the private runtime.
shell-script-fails-syntax-check [usr/lib/paperpull/python/lib/python3.12/cgi.py]

# Playwright invokes its CLI with the Node interpreter shipped in its wheel.
missing-dep-for-interpreter * [usr/lib/paperpull/python/lib/python3.12/site-packages/playwright/driver/package/cli.js]
""")
    return app


def audit(stage: Path) -> None:
    for path in stage.rglob("*"):
        rel = path.relative_to(stage)
        if private(rel) or (rel.parts[0] == "DEBIAN" and rel.name not in ("DEBIAN", "control")):
            raise ValueError("The package payload contains a private or forbidden path.")
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            target = path.readlink()
            if (target.is_absolute() or not path.resolve(strict=True).is_relative_to(stage)
                    or private(path.resolve().relative_to(stage))):
                raise ValueError("The package payload contains an unsafe link.")
        elif not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)) or info.st_mode & 0o7022:
            raise ValueError("The package payload contains an unsafe type or mode.")


def notices(stage: Path, app: Path, version: str, epoch: int, commit: str) -> None:
    doc = stage / "usr/share/doc/paperpull"
    for name in DOCS:
        copy(app / name, doc / name)
    for file in sorted((app / "python").rglob("*")):
        rel = file.relative_to(app / "python")
        name = file.name.lower()
        named = name.startswith(("license", "notice", "thirdpartynotices",
                                 "copying", "credits", "copyright"))
        licensed = "licenses" in {part.lower() for part in rel.parts[:-1]}
        if file.is_file() and file.suffix != ".py" and (named or licensed):
            put(doc / "licenses" / rel, file.read_bytes())
    source = f"{HOMEPAGE}/tree/{commit}"
    put(doc / "copyright", f"""Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: PaperPull
Source: {source}

Files: *
Copyright: 2026 PaperPull and the PaperPull contributors
License: AGPL-3.0-only
 See LICENSE, NOTICE.md and LICENSE-MIT in this directory.

Files: usr/lib/paperpull/python/*
Copyright: The Python and wheel authors
License: see-third-party-notices
 See the licenses directory for the runtime and wheel license texts.
""")
    change = (f"paperpull ({deb_version(version)}) noble; urgency=medium\n\n"
              f"  * Package PaperPull {version} for Ubuntu.\n\n"
              f" -- {MAINTAINER}  {formatdate(epoch, localtime=False)}\n")
    put(doc / "changelog.Debian.gz", gzip.compress(change.encode(), mtime=0))
    put(doc / "changelog.gz", gzip.compress((REPO / "CHANGELOG.md").read_bytes(), mtime=0))
    put(doc / "source", source + "\n")


def normalize(stage: Path, epoch: int) -> None:
    for path in [stage, *stage.rglob("*")]:
        if not path.is_symlink():
            mode = path.stat().st_mode
            path.chmod(0o755 if stat.S_ISDIR(mode) or mode & 0o111 else 0o644)
        os.utime(path, (epoch, epoch), follow_symlinks=False)


def control(stage: Path, version: str, libraries: str) -> dict:
    deps = [d.strip() for d in libraries.split(",") if d.strip()]
    names = {d.split()[0] for d in deps}
    deps.extend(d for d in DECLARE if d not in names)
    size = sum(path.lstat().st_blocks * 512 for path in stage.rglob("*")
               if path.relative_to(stage).parts[0] != "DEBIAN")
    fields = {"Package": "paperpull", "Version": deb_version(version), "Architecture": "amd64",
              "Maintainer": MAINTAINER, "Section": "utils", "Priority": "optional",
              "Homepage": HOMEPAGE, "Depends": ", ".join(deps), "Installed-Size": str((size + 1023) // 1024)}
    put(stage / "DEBIAN/control", "".join(f"{key}: {val}\n" for key, val in fields.items())
        + "Description: Local read-only downloader for statements and receipts\n"
          " PaperPull opens a local panel. Install Google Chrome stable separately\n"
          " to sign in to providers.\n")
    return fields


def needed(path: Path) -> list[str]:
    out = subprocess.run(["readelf", "-d", "-W", str(path)], check=True,
                         capture_output=True, text=True).stdout
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", out)


def analyzable(stage: Path, elf: list[Path]) -> list[Path]:
    """Leave out a stub such as python-build-standalone's libpython3.so.

    It names libpython3.12.so.1.0 by a literal $ORIGIN path, which
    dpkg-shlibdeps cannot follow. Leave it out only when that path stays
    inside the stage and another analyzed file already needs every system
    library it needs, so the dependency list loses nothing.
    """
    needs = {path: needed(path) for path in elf}
    stubs = [path for path, names in needs.items() if any("$ORIGIN" in n for n in names)]
    keep = [path for path in elf if path not in stubs]
    covered = {n for path in keep for n in needs[path]}
    for stub in stubs:
        for name in needs[stub]:
            if "$ORIGIN" in name:
                target = Path(name.replace("$ORIGIN", str(stub.parent))).resolve()
                if not target.is_relative_to(stage.resolve()) or not target.is_file():
                    raise ValueError("A staged library needs a file outside the package.")
            elif name not in covered:
                raise ValueError("A staged library needs a system library nothing else accounts for.")
    return keep


def libraries(stage: Path, work: Path) -> str:
    elf = []
    for path in sorted(stage.rglob("*")):
        if path.is_file() and not path.is_symlink():
            with path.open("rb") as stream:
                if stream.read(4) == b"\x7fELF":
                    elf.append(path)
    if not elf:
        raise ValueError("The staged runtime contains no ELF executables.")
    elf = analyzable(stage, elf)
    # Treat private libraries as part of the same package. System libraries
    # still need dpkg symbols or shlibs records and unresolved ELF loads fail.
    put(work / "debian/control",
        f"Source: paperpull\nSection: utils\nPriority: optional\nMaintainer: {MAINTAINER}\n\n"
        "Package: paperpull\nArchitecture: amd64\nDescription: PaperPull\n")
    dirs = sorted({p.parent for p in elf if ".so" in p.name})
    out = command("dpkg-shlibdeps", "-O", "-xpaperpull", f"-S{stage}",
                  *(f"-l{p}" for p in dirs), *(f"-e{p}" for p in elf), cwd=work)
    key = "shlibs:Depends="
    if not out.startswith(key) or not out[len(key):]:
        raise ValueError("dpkg-shlibdeps did not resolve the runtime dependencies.")
    return out[len(key):]


def prune(runtime: Path) -> None:
    for path in (runtime / "include", runtime / "share/man", runtime / "lib/pkgconfig"):
        if path.exists():
            shutil.rmtree(path)
    lib = runtime / "lib"
    for path in (*lib.glob("libtcl*"), *lib.glob("libtk*"), lib / "tcl9.0", lib / "tk9.0",
                 *lib.glob("python3.12/lib-dynload/_tkinter*.so")):
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)
    for path in sorted(runtime.rglob("*"), reverse=True):
        if path.is_symlink():
            continue
        if path.is_dir() and path.name in {"__pycache__", "test", "tests", "idlelib", "tkinter",
                                         "turtledemo", "ensurepip", "config-3.12-x86_64-linux-gnu"}:
            shutil.rmtree(path)
        elif path.suffix in (".a", ".pyc", ".pyo") or path.name == "direct_url.json":
            path.unlink()
    # These are wheel console entry points whose shebangs name the staging
    # interpreter. The package uses modules and the Playwright driver directly.
    for path in (runtime / "bin").iterdir():
        if not re.fullmatch(r"python(?:3(?:\.12)?)?", path.name):
            path.unlink()


def smoke(app: Path, env: dict) -> None:
    py = app / "python/bin/python3"
    check_python_version(py, PY_VERSION, env=env)
    subprocess.run([py, "-c", "import app, playwright, pypdf, paperpull_core, openpyxl, pdfplumber"],
                   cwd=app / "gui", env=env, check=True)
    subprocess.run([py, "-m", "playwright", "--version"], cwd=app, env=env, check=True)
    chase = app / "templates/apps/chase"
    subprocess.run([py, chase / "chase_docs.py", "--help"], cwd=chase, env=env,
                   stdout=subprocess.DEVNULL, check=True)
    subprocess.run([py, app / "paperpull.py", "--root", app / "templates/apps", "list"],
                   cwd=app, env=env, stdout=subprocess.DEVNULL, check=True)


def blockers() -> list[str]:
    missing = []
    if not re.fullmatch(r"[0-9a-f]{64}", PBS_SHA256):
        missing.append(f"Pin {pbs_asset()} from python-build-standalone {PBS_TAG} SHA256SUMS.")
    if not LOCK.is_file():
        missing.append("Generate requirements-linux-x86_64.txt with python packaging/lock.py --linux.")
    return missing


def build(version: str, commit: str, epoch: int, offline: bool) -> None:
    cache = DIST / "cache"
    archive = cache / pbs_asset()
    if offline and not archive.is_file():
        raise ValueError("The pinned Python archive is missing from dist/ubuntu/cache.")
    fetch(f"https://github.com/astral-sh/python-build-standalone/releases/download/{PBS_TAG}/{pbs_asset()}",
          archive, sha256=PBS_SHA256)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PIP_", "PYTHON"))}
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1",
               PIP_CONFIG_FILE=os.devnull, PIP_INDEX_URL="https://pypi.org/simple",
               SOURCE_DATE_EPOCH=str(epoch))
    if offline:
        env.update(PIP_NO_INDEX="1", PIP_FIND_LINKS=(cache / "wheels").as_uri())
    with tempfile.TemporaryDirectory(dir=DIST) as tmp:
        work = Path(tmp)
        stage = work / "debian/paperpull"
        app = code(stage)
        with tarfile.open(archive) as tar:
            tar.extractall(app, filter="data")
        py = app / "python/bin/python3"
        check_python_version(py, PY_VERSION, env=env)
        install_locked(py, LOCK, env=env)
        prune(app / "python")
        notices(stage, app, version, epoch, commit)
        normalize(stage, epoch)
        audit(stage)
        fields = control(stage, version, libraries(stage, work))
        normalize(stage, epoch)
        audit(stage)
        smoke(app, env)
        filename = f"paperpull_{version}_amd64.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", stage, work / filename],
                       env=env, check=True)
        for key, value in fields.items():
            if command("dpkg-deb", "--field", work / filename, key) != value:
                raise ValueError("The package control fields did not round-trip.")
        unpacked = work / "unpacked"
        subprocess.run(["dpkg-deb", "-R", work / filename, unpacked], check=True)
        audit(unpacked)
        smoke(unpacked / "usr/lib/paperpull", env)
        artifact = DIST / "artifact"
        artifact.mkdir(exist_ok=True)
        sha = digest(work / filename)
        if (artifact / filename).exists() and digest(artifact / filename) != sha:
            raise ValueError("This build directory already has different bytes for that version.")
        (work / filename).replace(artifact / filename)
        put(artifact / "SHA256SUMS.txt", f"{sha}  {filename}\n")
        put(artifact / "provenance.json", json.dumps({
            "commit": commit, "tag": f"v{version}", "workflow_run": os.getenv("GITHUB_RUN_ID", ""),
            "workflow_attempt": os.getenv("GITHUB_RUN_ATTEMPT", ""),
            "builder_image": os.getenv("ImageOS", "ubuntu24") + "/" + os.getenv("ImageVersion", "local"),
            "python": PY_VERSION, "python_archive": pbs_asset(), "python_sha256": PBS_SHA256,
            "lock_sha256": digest(LOCK), "file": filename, "sha256": sha, "control": fields,
        }, indent=2) + "\n")
        print(f"{filename}  {(artifact / filename).stat().st_size} bytes\n{sha}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--offline", action="store_true")
    args = parser.parse_args(argv)
    version = (REPO / "VERSION").read_text().strip()
    print(f"paperpull_{version}_amd64.deb  Debian Version {deb_version(version)}")
    missing = blockers()
    if args.dry_run or missing:
        for problem in missing:
            print(problem)
        return 1 if missing else 0
    os_release = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    if (os_release.get("ID"), os_release.get("VERSION_ID", "").strip('"'),
            command("dpkg", "--print-architecture")) != ("ubuntu", "24.04", "amd64"):
        raise ValueError("Build on Ubuntu 24.04 LTS amd64.")
    if command("git", "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("Build from a clean tagged tree.")
    commit = command("git", "rev-parse", "HEAD")
    if command("git", "rev-parse", f"refs/tags/v{version}^{{commit}}") != commit:
        raise ValueError("VERSION and the tag must name this commit.")
    if os.getenv("GITHUB_ACTIONS") == "true" and (
            os.getenv("GITHUB_REF") != f"refs/tags/v{version}" or os.getenv("GITHUB_SHA") != commit):
        raise ValueError("The workflow tag and commit must match the checkout.")
    epoch = int(command("git", "show", "-s", "--format=%ct", commit))
    build(version, commit, epoch, args.offline)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
