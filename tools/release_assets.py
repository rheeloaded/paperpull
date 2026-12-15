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

import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
# What the server's setup needs from the repo, all of it in server/, the
# HTTPS setup's compose file and Caddy's settings among it.
SERVER_FILES = ("compose.yaml", "compose.https.yaml", "Caddyfile", "seccomp-chrome.json")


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
    return windows + [
            "PaperPull-%s-arm64.dmg" % version,
            "PaperPull-%s-x86_64.dmg" % version,
            server_kit_name(version)]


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
            server_kit_name(version): "PaperPull Server setup files"}
    use = uses.get(name)
    return "%s (%s)" % (use, name) if use else name


def downloads_section(version: str) -> str:
    text = _downloads_section(version)
    if windows_ships(version):
        return text
    return "".join(line for line in text.splitlines(keepends=True) if not line.startswith("- **Windows"))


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
            "- **PaperPull Server**, `PaperPull-Server-{v}.zip`. The two setup files the "
            "guide asks for. The server itself downloads from "
            "`ghcr.io/rheeloaded/paperpull-server` when you start it.\n"
            "- **Source code**, the two archives GitHub adds, for running PaperPull from "
            "source on Linux or anywhere else.\n").format(v=version)


def outside_code(lines: list) -> list:
    """For each line, whether it is outside a fenced code block, so an
    example in the notes is never taken for their own Downloads heading. Fences as
    CommonMark has them. One opens with three or more backticks or tildes
    indented up to three spaces, a backtick one with no backtick after it,
    and closes with the same character, at least as many, and nothing
    after them but spaces or tabs. A fence never closed runs to the end."""
    out, fence = [], None
    for line in lines:
        line = line.rstrip("\r")
        if fence is None:
            mark = re.match(r" {0,3}(`{3,}|~{3,})(.*)", line)
            if mark and not (mark.group(1)[0] == "`" and "`" in mark.group(2)):
                fence = mark.group(1)
                out.append(False)
            else:
                out.append(True)
            continue
        out.append(False)
        close = re.fullmatch(r" {0,3}(`{3,}|~{3,})[ \t]*", line)
        if close and close.group(1)[0] == fence[0] and len(close.group(1)) >= len(fence):
            fence = None
    return out


def downloads_span(notes_lines: list) -> tuple:
    """(first line, line after the last) of the Downloads section, by the
    heading's own line outside any code block, up to the next heading.
    None when there is none."""
    plain = outside_code(notes_lines)
    heads = [i for i, line in enumerate(notes_lines) if plain[i] and re.fullmatch(r"## Downloads[ \t]*\r?", line)]
    if not heads:
        return None
    start = heads[0] + 1
    end = next((i for i in range(start, len(notes_lines)) if plain[i] and re.match(r"#{1,2} ", notes_lines[i])),
               len(notes_lines))
    return start, end


CODE_IN_DOWNLOADS = "the Downloads section holds a code block, which this does not read. Edit the notes by hand"


def has_code(lines: list) -> bool:
    """Whether the lines hold a code block, a fence, a <pre> or <code> tag,
    or a line indented four spaces that does not go on with a list item.
    Notes like that are never read here, as where Markdown ends such a block
    is too easily misread. A fence is three or more backticks or tildes and
    an info string with no backtick, never a code span on a line of text."""
    item = False
    for line in lines:
        body = line.rstrip("\r").expandtabs(4)
        if not body.strip():
            continue
        text = body.lstrip(" ")
        indent = len(body) - len(text)
        if re.match(r"(`{3,}[^`]*|~{3,}.*)$", text) or re.search(r"<(pre|code)\b", body, re.I):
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
    # The heading's own line, never "## Downloads" said in a sentence or
    # shown in a code block.
    lines = notes.split("\n")
    found = downloads_span(lines)
    if found:
        if has_code(lines[found[0]:found[1]]):
            raise ValueError(CODE_IN_DOWNLOADS)
        if not windows_ships(version):
            section = "\n".join(lines[found[0]:found[1]])
            windows = r"^- \*\*Windows|setup\.exe|\bPaperPull-%s\.(zip|msix)\b" % re.escape(version)
            if re.search(windows, section, re.M):
                raise ValueError("%s ships no Windows files, and the notes' Downloads section names one. "
                                 "Take the Windows lines out of it" % version)
        return notes
    return notes.rstrip("\n") + "\n\n" + downloads_section(version)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 3 and args[0] == "kit":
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
