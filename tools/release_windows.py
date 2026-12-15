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
either file, other than the record's, is refused, no file is replaced or
deleted, and the Mac and
Server files are read before and after and must be the same. Then the
notes' Windows lines are updated (windows_notes), shown first by plan,
from the notes as they are just before the edit, which must still be
the ones plan read. An attach that stops partway says exactly which files
are public, and run again it takes a Windows file already there as done
when its SHA-256 is the record's and adds only what is missing.

Like tools/release.sh, this is a step a person runs. attach publishes.
"""
from __future__ import annotations

import difflib
import json
import re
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
# The Downloads heading, as a person may leave it, spaces after included.
DOWNLOADS = re.compile(r"^## Downloads[ \t]*$", re.M)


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
    out, said, downloads, inside = [], False, False, False
    for line, plain in zip(lines, release_assets.outside_code(lines)):
        if plain and re.match(r"#{1,2} ", line):
            inside = bool(DOWNLOADS.fullmatch(line))
        if any(line.startswith(p.format(v=version)) for p in PENDING):
            # Where a code block ends is too easily misread to leave one alone.
            if not plain:
                raise Refused("the notes show the Windows paragraph in a code block. Edit them by hand")
            out.append(HERE_NOW.format(v=version))
            said = True
            continue
        # Only the Downloads section's own line, never one like it elsewhere.
        if inside and plain and line.startswith(COMING):
            out.extend(windows_lines(version))
            downloads = True
            continue
        out.append(line)
    # The Downloads section alone, up to the next heading, never one shown
    # in a code block, so a Windows bullet under Troubleshooting is not one.
    # Its Windows lines count only when they are this version's own, and
    # any other Windows line in it, an earlier version's, is put back as
    # this version's.
    found = release_assets.downloads_span(out)
    if not found:
        raise Refused("the notes have no Downloads section, so where the Windows lines go is not clear")
    start, end = found
    section, want = out[start:end], windows_lines(version)
    if release_assets.has_code(section):
        raise Refused(release_assets.CODE_IN_DOWNLOADS)
    if not all(line in section for line in want):
        stale = [i for i, line in enumerate(section) if line.startswith("- **Windows")]
        if stale:
            new = section[:stale[0]] + want + [line for line in section[stale[0]:]
                                                if not line.startswith("- **Windows")]
        else:
            lead = next((i for i, line in enumerate(section) if line.strip()), len(section))
            new = [""] + want + section[lead:]
        out = out[:start] + new + out[end:]
    text = "\n".join(out)
    # All of the notes, code blocks included, as where one ends is too
    # easily misread.
    if not said and HERE_NOW.format(v=version) not in text and "Windows installer and zip for" in text:
        raise Refused("the notes speak of the Windows files in words this does not know")
    return text


def gh(*args: str, timeout: int = 1800) -> str:
    # Never the command line in what is said: an upload's names the file's
    # full local path.
    verb = " ".join(a for a in args[:2] if not a.startswith("-"))
    try:
        p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Refused("gh %s timed out after %d s" % (verb, timeout))
    except OSError:
        raise Refused("gh could not be run")
    if p.returncode != 0:
        # gh's own words can name any path or account, so only its code.
        raise Refused("gh %s failed, exit %d" % (verb, p.returncode))
    return p.stdout


def others(assets: list, version: str) -> list:
    windows = set(windows_sign.windows_files(version).values())
    return sorted((a["name"], a.get("size"), a.get("label"), a.get("id")) for a in assets
                  if a["name"] not in windows)


def asset_sha256(asset: dict, tag: str, gh=gh) -> str:
    """The SHA-256 GitHub holds for an asset, as it says, or of the file
    downloaded when it does not say."""
    digest = asset.get("digest") or ""
    if digest.startswith("sha256:"):
        return digest[len("sha256:"):]
    import hashlib
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        gh("release", "download", tag, "-R", REPO, "-p", asset["name"], "-D", tmp)
        return hashlib.sha256((Path(tmp) / asset["name"]).read_bytes()).hexdigest()


def signing_folder(version: str) -> Path:
    return HERE / ".release" / "windows-signing" / version / "final"


def take_copy(version: str, into: Path) -> Path:
    """The signing folder copied once into a private folder, which attach
    then checks and uploads from, so a folder put back meanwhile is never
    what goes up. Its stage manifest comes along, from beside it for a
    record made before sign kept one in it."""
    import shutil
    source = signing_folder(version)
    if not (source / "record.json").is_file():
        raise Refused("no Windows signing record for %s" % version)
    final = into / "final"
    shutil.copytree(source, final)
    kept = source.parent / "unsigned" / "manifest.json"
    if not (final / "stage-manifest.json").is_file() and kept.is_file():
        shutil.copyfile(kept, final / "stage-manifest.json")
    return final


def prepare(version: str, gh=gh, final: Path = None) -> dict:
    """Everything checked, nothing changed. What attach needs. A Windows
    file the release has already is taken as done only when it is exactly
    the record's, by SHA-256, as an attach stopped halfway leaves it. final
    is the signing folder, or attach's own copy of it."""
    tag = "v" + version
    local = subprocess.run(["git", "-C", str(HERE), "rev-parse", "--verify", "--quiet", "refs/tags/%s^{commit}" % tag],
                           capture_output=True, text=True)
    if local.returncode != 0:
        raise Refused("no tag %s here" % tag)
    sha = local.stdout.strip()
    remote = json.loads(gh("api", "repos/%s/commits/refs/tags/%s" % (REPO, tag)))["sha"]
    if remote != sha:
        raise Refused("%s is %s here and %s on GitHub" % (tag, sha, remote))
    final = final or signing_folder(version)
    try:
        record = windows_sign.check_record(final, version, sha)
    except windows_sign.Stop as e:
        raise Refused(str(e))
    release = json.loads(gh("api", "repos/%s/releases/tags/%s" % (REPO, tag)))
    if release.get("draft"):
        raise Refused("%s is a draft. tools/release.sh makes a release with its Windows files" % tag)
    names = windows_sign.windows_files(version)
    there = {a["name"]: a for a in release.get("assets", [])}
    files, already = [], []
    for kind in ("setup", "zip"):
        name = names[kind]
        if name in there:
            if asset_sha256(there[name], tag, gh) != record["files"][name]:
                raise Refused("%s already has a %s that is not the signed one, and nothing on a release is "
                              "replaced" % (tag, name))
            already.append(name)
        else:
            files.append((final / name, release_assets.label(name, version)))
    notes = (release.get("body") or "").replace("\r\n", "\n")
    return {"tag": tag, "sha": sha, "final": final, "release": release, "notes": notes,
            "new_notes": windows_notes(notes, version), "files": files, "already": already,
            "hashes": {names[kind]: record["files"][names[kind]] for kind in ("setup", "zip")}}


def show(plan: dict) -> None:
    print("%s at %s, from %s" % (plan["tag"], plan["sha"],
                                 windows_sign.shown(signing_folder(plan["tag"][1:]), HERE)))
    for name in plan["already"]:
        print("  has %s already, the signed one" % name)
    for path, label in plan["files"]:
        print("  adds %s as %r" % (path.name, label))
    diff = difflib.unified_diff(plan["notes"].splitlines(), plan["new_notes"].splitlines(),
                                "notes now", "notes after", lineterm="", n=1)
    print("\n".join(diff) or "  the notes stay as they are")


class Partly(Exception):
    """attach stopped after something became public. Says what."""


def said(e: BaseException) -> str:
    """An error in one line, its kind when it has no words of its own, and
    never a command line or a local path."""
    if isinstance(e, KeyboardInterrupt):
        return "stopped by Ctrl-C"
    if isinstance(e, subprocess.TimeoutExpired):
        return "timed out after %d s" % e.timeout
    if isinstance(e, subprocess.CalledProcessError):
        return "a command exited %d" % e.returncode
    if isinstance(e, OSError):
        return e.strerror or type(e).__name__
    # Words of its own only from these tools, never from anything else,
    # whose text can name a path or a command.
    if isinstance(e, (Refused, Partly, windows_sign.Stop)):
        text = str(e).strip()
        return text.splitlines()[-1] if text else type(e).__name__
    return type(e).__name__


def attach(version: str, gh=gh) -> None:
    import shutil
    import tempfile
    tmp = tempfile.mkdtemp(prefix="paperpull-attach-")
    try:
        _attach(version, gh, take_copy(version, Path(tmp)))
    finally:
        # A copy that cannot be taken away, a file Windows holds open, is
        # left, and never stands in for what attach says went public.
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except (Exception, KeyboardInterrupt):
            pass


def _attach(version: str, gh, final: Path) -> None:
    plan = prepare(version, gh, final)
    show(plan)
    tag, release_id = plan["tag"], plan["release"]["id"]
    before = others(plan["release"]["assets"], version)
    public, maybe = list(plan["already"]), []
    notes_saved = False

    def stopped(why: str, notes: str = None) -> Partly:
        if notes is None:
            notes = "its notes say so now" if notes_saved else "its notes are as they were"
        now = ", ".join(public) if public else "no Windows file"
        also = " and %s may be" % ", ".join(maybe) if maybe else ""
        return Partly("%s. %s on %s is public now%s, and %s. Look at the release, then "
                      "run attach again to finish, which adds only what is missing" % (why, now, tag, also, notes))

    def look() -> dict:
        try:
            return json.loads(gh("api", "repos/%s/releases/%d" % (REPO, release_id)))
        except (Exception, KeyboardInterrupt) as e:
            raise stopped("the release could not be read, %s" % said(e))

    # One file at a time, so a failure says exactly which went up. From the
    # first upload on, every way out says what is public, a timeout or an
    # interrupt included.
    try:
        for path, label in plan["files"]:
            failed = None
            maybe.append(path.name)
            try:
                gh("release", "upload", tag, "-R", REPO, "%s#%s" % (path, label))
            except (Exception, KeyboardInterrupt) as e:
                failed = e
            after = look()
            maybe.remove(path.name)
            sizes = {a["name"]: a.get("size") for a in after.get("assets", [])}
            if path.name in sizes:
                public.append(path.name)
            if failed is not None:
                raise stopped("%s did not go up, %s" % (path.name, said(failed)))
            if sizes.get(path.name) != path.stat().st_size:
                raise stopped("%s did not go up whole" % path.name)
            if others(after.get("assets", []), version) != before:
                raise stopped("the release's other files changed while %s went up. Look at it now" % path.name)

        # Both Windows files, as they are now, by their SHA-256, so notes that
        # name them never go out after one was taken away meanwhile. And the
        # notes as they are now, which someone may have edited meanwhile.
        # GitHub's release edit cannot be made conditional on what it replaces,
        # so an edit saved between this read and the edit below is still lost.
        now = look()
        if others(now.get("assets", []), version) != before:
            raise stopped("the release's other files changed meanwhile, so the notes were left alone. Look at it now")
        there = {a["name"]: a for a in now.get("assets", [])}
        for name, digest in plan["hashes"].items():
            if name not in there:
                raise stopped("%s is no longer on the release, so the notes were left alone" % name)
            if asset_sha256(there[name], tag, gh) != digest:
                raise stopped("%s on the release is not the signed one now, so the notes were left alone" % name)
        body = (now.get("body") or "").replace("\r\n", "\n")
        if body == plan["new_notes"]:
            notes_saved = True
            print("the notes say so already")
        elif body != plan["notes"]:
            raise stopped("the notes changed since they were read, so they were left alone. Check them, "
                          "then run attach again")
        else:
            notes_file = plan["final"].parent / "notes-after.md"
            notes_file.write_text(windows_notes(body, version), encoding="utf-8", newline="\n")
            try:
                gh("release", "edit", tag, "-R", REPO, "--notes-file", str(notes_file))
                notes_saved = True
            except (Exception, KeyboardInterrupt) as e:
                # GitHub may have saved it and only the answer was lost.
                try:
                    back = json.loads(gh("api", "repos/%s/releases/%d" % (REPO, release_id)))
                except (Exception, KeyboardInterrupt) as again:
                    raise stopped("the notes edit got no answer, %s, and the release could not be read back, %s"
                                  % (said(e), said(again)),
                                  notes="whether its notes changed is not known. Its page shows them, and "
                                        "attach run again leaves notes that already say so alone")
                if (back.get("body") or "").replace("\r\n", "\n") == plan["new_notes"]:
                    notes_saved = True
                    print("the notes were changed, though gh said %s" % said(e))
                else:
                    raise stopped("the notes were not changed, %s" % said(e))
        print("done. https://github.com/%s/releases/tag/%s" % (REPO, tag))
    except Partly:
        raise
    except (Exception, KeyboardInterrupt) as e:
        raise stopped("it stopped, %s" % said(e))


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
    except Partly as e:
        print(str(e), file=sys.stderr)
        return 1
    except Refused as e:
        print("nothing was changed on the release, %s" % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        # Before attach's first upload, which says what went public itself.
        print("nothing was changed on the release, stopped by Ctrl-C", file=sys.stderr)
        return 130
    except Exception as e:
        # Before attach's first upload, so nothing changed. Its kind only.
        print("nothing was changed on the release, it stopped on %s" % type(e).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
