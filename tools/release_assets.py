"""What a release carries besides its packages, for tools/release.sh.

    python tools/release_assets.py kit 0.44.0 <folder>           PaperPull-Server-0.44.0.zip there
    python tools/release_assets.py label <file name> 0.44.0      the label the Assets list shows
    python tools/release_assets.py notes 0.44.0 <notes> <out>    the notes, ending with Downloads
    python tools/release_assets.py assets 0.44.0 <folder>        every file, in order, or what is missing

PaperPull Server has no package of its own. The Server image workflow
publishes its image to GitHub's container registry when the release is
published, and what a person needs besides is compose.yaml and the security
profile beside it. So the release carries those two as a zip, taken from the
release's own tag and nothing else, with a note on where the setup guide is.

Every file in the Assets list carries a label that says what it is for, and
the notes end with a Downloads section that says the same at more length,
unless they already have one. 0.43.0 got all three by hand after it was
published, and these keep every later release the same.

A release carries every one of its files or is not made. The Downloads
section names each of them whether or not it came down, so a release that
went out without one would point people at a file it does not have.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# What the server's setup needs from the repo, all of it in server/, the
# HTTPS setup's compose file and Caddy's settings among it.
SERVER_FILES = ("compose.yaml", "compose.https.yaml", "Caddyfile", "seccomp-chrome.json")
UBUNTU_ARTIFACT = "PaperPull-ubuntu-amd64"
UBUNTU_SUMS = "SHA256SUMS-ubuntu.txt"
UBUNTU_PLATFORM = "Ubuntu 24.04 LTS amd64"
GITHUB = "https://github.com/rheeloaded/paperpull"


def ubuntu_ships(version: str) -> bool:
    return "-" not in version


def ubuntu_name(version: str) -> str:
    return f"paperpull_{version}_amd64.deb"


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def collect_ubuntu(version: str, commit: str, run: str, attempt: str, root: Path, flat: Path) -> str:
    """Verify the exact artifact from the selected Ubuntu run before copying it."""
    folder = root / UBUNTU_ARTIFACT
    name = ubuntu_name(version)
    expected = {name, "SHA256SUMS.txt", "provenance.json"}
    entries = list(root.iterdir())
    if entries != [folder] or not folder.is_dir() or folder.is_symlink():
        raise ValueError("The Ubuntu run did not supply exactly the expected artifact.")
    if {p.name for p in folder.iterdir()} != expected or any(
            p.is_symlink() or not p.is_file() for p in folder.iterdir()):
        raise ValueError("The Ubuntu artifact must contain one package, checksum and build record.")
    sha = sha256(folder / name)
    if (folder / "SHA256SUMS.txt").read_text().splitlines() != [f"{sha}  {name}"]:
        raise ValueError("The Ubuntu package does not match its checksum.")
    record = json.loads((folder / "provenance.json").read_text())
    if not isinstance(record, dict) or any(record.get(k) != v for k, v in {
            "file": name, "sha256": sha, "commit": commit, "tag": f"v{version}",
            "workflow_run": run, "workflow_attempt": attempt}.items()):
        raise ValueError("The Ubuntu build record does not match the package or selected tag run.")
    control = record.get("control")
    if not isinstance(control, dict) or any(control.get(k) != v for k, v in {
            "Package": "paperpull", "Version": f"{version}-1", "Architecture": "amd64",
            "Maintainer": "PaperPull <support@paperpull.net>", "Section": "utils",
            "Priority": "optional", "Homepage": GITHUB}.items()):
        raise ValueError("The Ubuntu build record has the wrong package control fields.")
    if (not control.get("Depends") or not re.fullmatch(r"[1-9][0-9]*", str(control.get("Installed-Size")))
            or not str(record.get("builder_image", "")).startswith("ubuntu24/")
            or not str(record.get("python", ""))
            or not str(record.get("python_archive", "")).endswith("-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz")
            or not re.fullmatch(r"[0-9a-f]{64}", str(record.get("python_sha256")))):
        raise ValueError("The Ubuntu build record is missing dependency or runtime metadata.")
    lock = subprocess.check_output(["git", "show", f"{commit}:packaging/requirements-linux-x86_64.txt"])
    if record.get("lock_sha256") != hashlib.sha256(lock).hexdigest():
        raise ValueError("The Ubuntu build record does not match the tag's wheel lock.")
    shutil.copyfile(folder / name, flat / name)
    shutil.copyfile(folder / "SHA256SUMS.txt", flat / UBUNTU_SUMS)
    return sha


def verify_release(version: str, checksum: str, release: dict, draft: bool) -> None:
    """Check GitHub's asset list and recorded digest before and after publication."""
    if (release.get("tag_name") != f"v{version}" or release.get("draft") is not draft):
        raise ValueError("GitHub returned a different release or publication state.")
    assets = release.get("assets") or []
    names = [a.get("name") for a in assets]
    if sorted(names) != sorted(release_files(version)):
        raise ValueError("GitHub's uploaded assets do not match the required release files.")
    package = ubuntu_name(version)
    sums = hashlib.sha256(f"{checksum}  {package}\n".encode()).hexdigest()
    for name, sha in ((package, checksum), (UBUNTU_SUMS, sums)):
        asset = next(a for a in assets if a["name"] == name)
        if asset.get("digest") != f"sha256:{sha}" or asset.get("state") != "uploaded":
            raise ValueError("GitHub's Ubuntu asset does not match the verified build.")



def server_kit_name(version: str) -> str:
    return "PaperPull-Server-%s.zip" % version


def server_readme(version: str) -> str:
    return ("PaperPull Server %s\n"
            "\n"
            "Put these files in a folder of their own on the machine that will run\n"
            "PaperPull Server. compose.https.yaml, with Caddyfile beside it, is the\n"
            "recommended setup, the panel by HTTPS. compose.yaml serves it by plain HTTP.\n"
            "Fill in the one you use and start it. The image downloads itself the first\n"
            "time. The setup guide walks through every step, a UGREEN NAS included.\n"
            "\n"
            "https://github.com/rheeloaded/paperpull/blob/v%s/SERVER.md\n" % (version, version))


def server_kit(version: str, out_dir, repo=REPO) -> Path:
    """PaperPull-Server-<version>.zip in out_dir. A folder of that name holds
    SERVER_FILES exactly as the tag v<version> has them, LF endings and all,
    whatever the working copy holds, and a README.txt that points to the
    setup guide."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / server_kit_name(version)
    prefix = "PaperPull-Server-%s/" % version
    with tempfile.TemporaryDirectory() as tmp:
        readme = Path(tmp) / "README.txt"
        readme.write_text(server_readme(version), encoding="utf-8", newline="\n")
        # A Windows checkout's core.autocrlf would hand the files over with
        # CRLF, and the files are for a Linux machine.
        subprocess.run(["git", "-C", str(repo), "-c", "core.autocrlf=false", "archive",
                        "--format=zip", "--prefix=" + prefix, "--add-file=" + str(readme),
                        "-o", str(out), "v%s:server" % version, *SERVER_FILES],
                       check=True)
    return out


def windows_ships(version: str) -> bool:
    """Whether a release of this version carries Windows. A suffixed
    prerelease, such as 0.31.0-kroger.1, does not: Windows is signed on the
    signing PC for plain N.N.N versions only (tools/windows_sign.py)."""
    return "-" not in version


def release_files(version: str) -> list:
    """Every file a release carries, in the order the Assets list shows
    them, which is the Downloads section's order, so the two Mac disk images
    sit together."""
    windows = ["PaperPull-%s-setup.exe" % version, "PaperPull-%s.zip" % version] if windows_ships(version) else []
    ubuntu = [ubuntu_name(version), UBUNTU_SUMS] if ubuntu_ships(version) else []
    return windows + [
            "PaperPull-%s-arm64.dmg" % version,
            "PaperPull-%s-x86_64.dmg" % version] + ubuntu + [server_kit_name(version)]


def missing_files(version: str, folder) -> list:
    """The release's files that are not in folder."""
    return [n for n in release_files(version) if not (Path(folder) / n).is_file()]


def label(name: str, version: str) -> str:
    """What the Assets list shows for a file, what it is for and then its
    name, since the name is still what downloads. A file not known here
    keeps its name."""
    uses = {"PaperPull-%s-setup.exe" % version: "Windows installer",
            "PaperPull-%s.zip" % version: "Windows, no installer",
            "PaperPull-%s-arm64.dmg" % version: "Mac with Apple Silicon",
            "PaperPull-%s-x86_64.dmg" % version: "Mac with an Intel processor",
            ubuntu_name(version): f"{UBUNTU_PLATFORM} (64-bit Intel or AMD)",
            UBUNTU_SUMS: "Ubuntu SHA-256 checksum",
            server_kit_name(version): "PaperPull Server setup files"}
    use = uses.get(name)
    return "%s (%s)" % (use, name) if use else name


def downloads_section(version: str) -> str:
    text = _downloads_section(version)
    if windows_ships(version):
        return text
    return "".join(line for line in text.splitlines(keepends=True)
                   if not line.startswith(("- **Windows", "- **Ubuntu")))


def _downloads_section(version: str) -> str:
    return ("## Downloads\n"
            "\n"
            "- **Windows**, `PaperPull-{v}-setup.exe`. The installer, with no admin rights "
            "and no Python needed. It also runs on Windows on ARM.\n"
            "- **Windows without an installer**, `PaperPull-{v}.zip`. The same program as "
            "a folder you unzip anywhere.\n"
            "- **Mac**, `PaperPull-{v}-arm64.dmg`. For Macs with Apple Silicon, signed and "
            "notarized.\n"
            "- **Intel Mac**, `PaperPull-{v}-x86_64.dmg`. The same, for Macs with an Intel "
            "processor.\n"
            "- **Ubuntu 24.04 LTS amd64**, `paperpull_{v}_amd64.deb`. Open the package in "
            "Ubuntu's graphical installer. Sign-in requires Google Chrome stable. "
            "The checksum is in `SHA256SUMS-ubuntu.txt`.\n"
            "- **PaperPull Server**, `PaperPull-Server-{v}.zip`. The two setup files the "
            "guide asks for. The server itself downloads from "
            "`ghcr.io/rheeloaded/paperpull-server` when you start it.\n"
            "- **Source code**, the two archives GitHub adds, for running PaperPull from "
            "source on Linux or anywhere else.\n").format(v=version)


CODE_BLOCK = "the notes hold a code block, which this does not read. Edit them by hand"


def has_code(notes: str) -> bool:
    """Whether the notes hold a code block anywhere, a fence, a <pre> or
    <code> tag, or a line indented four spaces that does not go on with a
    list item. Notes like that are never read here, as where Markdown ends
    such a block is too easily misread. No release's notes have had one."""
    item = False
    for line in notes.split("\n"):
        body = line.rstrip("\r").expandtabs(4)
        if not body.strip():
            continue
        text = body.lstrip(" ")
        indent = len(body) - len(text)
        if text.startswith(("```", "~~~")) or re.search(r"<(pre|code)\b", body, re.I):
            return True
        if indent >= 4:
            if not item:
                return True
        elif re.match(r"([-*+]|\d{1,9}[.)])( |$)", text):
            item = True
        elif indent == 0:
            item = False
    return False


def with_downloads(notes: str, version: str) -> str:
    """The notes, ending with the Downloads section unless they have one.
    A release with no Windows files whose own Downloads section names one
    is refused (ValueError), rather than have it offer a file it lacks."""
    if has_code(notes):
        raise ValueError(CODE_BLOCK)
    # The heading's own line, never "## Downloads" said in a sentence.
    heading = re.search(r"^## Downloads[ \t]*\r?$", notes, re.M)
    if heading:
        section = notes[heading.end():]
        section = re.split(r"^#{1,2} ", section, maxsplit=1, flags=re.M)[0]
        ubuntu_files = set(re.findall(r"paperpull_[A-Za-z0-9.~_-]+\.deb", section))
        if ubuntu_ships(version):
            if (ubuntu_files != {ubuntu_name(version)} or UBUNTU_SUMS not in section
                    or UBUNTU_PLATFORM not in section or "Google Chrome stable" not in section
                    or "installer" not in section.lower()):
                raise ValueError("The Downloads section must give the expected Ubuntu package, "
                                 "checksum, installer steps and Chrome requirement")
        elif ubuntu_files or UBUNTU_SUMS in section or UBUNTU_PLATFORM in section:
            raise ValueError("This preview ships no Ubuntu package. Remove it from Downloads")
        if not windows_ships(version):
            windows = r"^- \*\*Windows|setup\.exe|\bPaperPull-%s\.(zip|msix)\b" % re.escape(version)
            if re.search(windows, section, re.M):
                raise ValueError("%s ships no Windows files, and the notes' Downloads section names one. "
                                 "Take the Windows lines out of it" % version)
        return notes
    return notes.rstrip("\n") + "\n\n" + downloads_section(version)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "ubuntu-artifact":
        if ubuntu_ships(args[1]):
            print(UBUNTU_ARTIFACT)
    elif len(args) == 7 and args[0] == "ubuntu":
        _, version, commit, run, attempt, root, flat = args
        try:
            print(collect_ubuntu(version, commit, run, attempt, Path(root), Path(flat)))
        except (OSError, ValueError, subprocess.CalledProcessError) as e:
            print(e, file=sys.stderr)
            return 1
    elif len(args) == 4 and args[0] == "verify-release":
        try:
            verify_release(args[1], args[2], json.load(sys.stdin), args[3] == "draft")
        except (OSError, ValueError, TypeError) as e:
            print(e, file=sys.stderr)
            return 1
    elif len(args) == 3 and args[0] == "kit":
        print(server_kit(args[1], args[2]))
    elif len(args) == 3 and args[0] == "label":
        print(label(args[1], args[2]))
    elif len(args) == 4 and args[0] == "notes":
        notes = Path(args[2]).read_text(encoding="utf-8")
        try:
            text = with_downloads(notes, args[1])
        except ValueError as e:
            print("%s. Nothing was published." % e, file=sys.stderr)
            return 1
        Path(args[3]).write_text(text, encoding="utf-8", newline="\n")
    elif len(args) == 3 and args[0] == "assets":
        gone = missing_files(args[1], args[2])
        if gone:
            print("the release would go out without %s, so it is not made. Nothing was"
                  " published." % ", ".join(gone), file=sys.stderr)
            return 1
        print("\n".join(release_files(args[1])))
    else:
        print("\n".join(__doc__.splitlines()[2:6]), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
