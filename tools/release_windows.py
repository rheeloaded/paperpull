"""Adds the signed Windows files to a release that is already published,
for the releases that went out with the Mac and Server files only while
Windows signing moved to the Certum certificate (0.74.0 to 0.77.0).

    python tools/release_windows.py plan 0.74.0      checks everything, changes nothing
    python tools/release_windows.py attach 0.74.0    adds the two files and updates the notes

The files come from tools/windows_sign.py's record in
.release/windows-signing/<version>/final, checked to be for the commit the
tag names, here and on GitHub, every file against the record. The
installer and the zip go up with the labels tools/release_assets.py gives
them, and nothing else on the release changes: a release that already has
either file is refused, no file is replaced or deleted, and the Mac and
Server files are read before and after and must be the same. Then the
notes' Windows lines are updated (windows_notes), shown first by plan.

Like tools/release.sh, this is a step a person runs. attach publishes.
"""
from __future__ import annotations

import difflib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import release_assets  # noqa: E402
import windows_sign  # noqa: E402

HERE = Path(__file__).resolve().parents[1]
REPO = "rheeloaded/paperpull"

PENDING = ("**The Windows installer and zip for {v} will be out shortly.**",
           "**The signed Windows installer and zip for {v} follow once the new code signing "
           "certificate is in place.**")
HERE_NOW = ("**The Windows installer and zip for {v} are here, signed with the new code signing "
            "certificate of TNE Enterprises LLC.** Every copy of PaperPull from before that certificate, "
            "{v} included, checks an update against the old one, so the panel will not install this "
            "installer, and a copy installed from it will not update itself either. Download "
            "`PaperPull-{v}-setup.exe` below and run it, over the copy you have. The panel updates by "
            "itself again from the first release that accepts the new certificate.")
COMING = "- **Windows**, coming shortly with the new signing certificate."


class Refused(Exception):
    pass


def windows_lines(version: str) -> list:
    """The Downloads section's two Windows lines, as a release made today
    has them."""
    return [line for line in release_assets.downloads_section(version).splitlines()
            if line.startswith("- **Windows")]


def windows_notes(notes: str, version: str) -> str:
    """The notes with the paragraph that said Windows was still to come
    replaced, and the Downloads section's Windows lines in place of the one
    that said so, or before the Mac lines where there was none. Nothing
    else changes, and notes already updated come back as they are."""
    lines = notes.replace("\r\n", "\n").split("\n")
    out, said, downloads = [], False, False
    for line in lines:
        if any(line.startswith(p.format(v=version)) for p in PENDING):
            out.append(HERE_NOW.format(v=version))
            said = True
            continue
        if line.startswith(COMING):
            out.extend(windows_lines(version))
            downloads = True
            continue
        out.append(line)
    text = "\n".join(out)
    if "## Downloads" not in text:
        raise Refused("the notes have no Downloads section, so where the Windows lines go is not clear")
    if not downloads and "- **Windows**" not in text:
        head, _, rest = text.partition("## Downloads\n")
        body = rest.lstrip("\n")
        text = head + "## Downloads\n\n" + "\n".join(windows_lines(version)) + "\n" + body
    if not said and HERE_NOW.format(v=version) not in text and "Windows installer and zip for" in text:
        raise Refused("the notes speak of the Windows files in words this does not know")
    return text


def gh(*args: str) -> str:
    p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=1800)
    if p.returncode != 0:
        raise Refused("gh %s failed, %s" % (" ".join(args[:3]), (p.stderr or p.stdout).strip()[-400:]))
    return p.stdout


def others(assets: list, version: str) -> list:
    windows = set(windows_sign.windows_files(version).values())
    return sorted((a["name"], a.get("size"), a.get("label"), a.get("id")) for a in assets
                  if a["name"] not in windows)


def prepare(version: str, gh=gh) -> dict:
    """Everything checked, nothing changed. What attach needs."""
    tag = "v" + version
    local = subprocess.run(["git", "-C", str(HERE), "rev-parse", "--verify", "--quiet", "refs/tags/%s^{commit}" % tag],
                           capture_output=True, text=True)
    if local.returncode != 0:
        raise Refused("no tag %s here" % tag)
    sha = local.stdout.strip()
    remote = json.loads(gh("api", "repos/%s/commits/refs/tags/%s" % (REPO, tag)))["sha"]
    if remote != sha:
        raise Refused("%s is %s here and %s on GitHub" % (tag, sha, remote))
    final = HERE / ".release" / "windows-signing" / version / "final"
    try:
        windows_sign.check_record(final, version, sha)
    except windows_sign.Stop as e:
        raise Refused(str(e))
    release = json.loads(gh("api", "repos/%s/releases/tags/%s" % (REPO, tag)))
    if release.get("draft"):
        raise Refused("%s is a draft. tools/release.sh makes a release with its Windows files" % tag)
    names = windows_sign.windows_files(version)
    have = [a["name"] for a in release.get("assets", [])]
    for kind in ("setup", "zip"):
        if names[kind] in have:
            raise Refused("%s already has %s, and nothing on a release is replaced" % (tag, names[kind]))
    notes = release.get("body") or ""
    return {"tag": tag, "sha": sha, "final": final, "release": release, "notes": notes,
            "new_notes": windows_notes(notes, version),
            "files": [(final / names[k], release_assets.label(names[k], version)) for k in ("setup", "zip")]}


def show(plan: dict) -> None:
    print("%s at %s, from %s" % (plan["tag"], plan["sha"], plan["final"]))
    for path, label in plan["files"]:
        print("  adds %s as %r" % (path.name, label))
    diff = difflib.unified_diff(plan["notes"].replace("\r\n", "\n").splitlines(), plan["new_notes"].splitlines(),
                                "notes now", "notes after", lineterm="", n=1)
    print("\n".join(diff) or "  the notes stay as they are")


def attach(version: str, gh=gh) -> None:
    plan = prepare(version, gh)
    show(plan)
    before = others(plan["release"]["assets"], version)
    gh("release", "upload", plan["tag"], "-R", REPO, *["%s#%s" % (p, label) for p, label in plan["files"]])
    after = json.loads(gh("api", "repos/%s/releases/%d" % (REPO, plan["release"]["id"])))
    if others(after["assets"], version) != before:
        raise Refused("the release's other files changed while the Windows files went up. Look at it now")
    names = {a["name"]: a.get("size") for a in after["assets"]}
    for path, _ in plan["files"]:
        if names.get(path.name) != path.stat().st_size:
            raise Refused("%s did not go up whole" % path.name)
    if plan["new_notes"] != plan["notes"].replace("\r\n", "\n"):
        notes_file = plan["final"].parent / "notes-after.md"
        notes_file.write_text(plan["new_notes"], encoding="utf-8", newline="\n")
        gh("release", "edit", plan["tag"], "-R", REPO, "--notes-file", str(notes_file))
    print("done. https://github.com/%s/releases/tag/%s" % (REPO, plan["tag"]))


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] not in ("plan", "attach"):
        print("\n".join(__doc__.splitlines()[4:6]), file=sys.stderr)
        return 2
    try:
        if args[0] == "plan":
            show(prepare(args[1]))
        else:
            attach(args[1])
    except Refused as e:
        print("nothing was changed on the release, %s" % e if args[0] == "plan" or "went up" not in str(e)
              else str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
