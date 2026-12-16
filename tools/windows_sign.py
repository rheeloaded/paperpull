"""Signs a Windows release with the Certum certificate on the signing PC,
run by the maintainer on the Linux machine that drives it.

    python tools/windows_sign.py sign 0.78.0
    python tools/windows_sign.py sign 0.74.0                       an earlier release, from main
    python tools/windows_sign.py sign 0.78.0 --ref some-branch    a rehearsal, never released
    python tools/windows_sign.py sign 0.74.0 --rehearsal --workflow-ref some-branch
    python tools/windows_sign.py install-agent
    python tools/windows_sign.py test-agent
    python tools/windows_sign.py check-record 0.78.0 <commit> <folder>    for tools/release.sh

The certificate's key is in SimplySign, which only the signing PC can use,
so no runner can sign. `sign` takes the tag's stage run of the Windows
package workflow (starting one if there is none), checks that it built the
tag's commit and that each file to sign is the one it staged, and sends the
30 files to the signing PC over SSH. The agent there (packaging/
windows_signing) signs them in the signed-in session. Every file that
comes back is checked here (tools/authenticode.py) to be the file that was
sent, signed by the pinned certificate and timestamped. The signed files go
to a draft release, never published and deleted again, and a package run
of the workflow builds the zip, the installer and the MSIX from them. The
installer goes back to the signing PC, is checked the same way, and the
three files land with SHA256SUMS.txt and record.json in
.release/windows-signing/<version>/final, where tools/release.sh takes them
from.

When SimplySign needs the maintainer, the job waits rather than fails. One
line starting WAITING is printed, once, and the job goes on by itself once
the signing PC can sign again, for up to two hours. Exit code 3 means the
wait ran out, 1 a failure, a signature or a file that is wrong, which stops
the job for good.

Run it again with the same version and it carries on where it stopped. The
state in .release/windows-signing/<version> is for one commit and one stage
run, and is never mixed with another. A file signed and checked is never
sent to be signed again.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import datetime
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

HERE = Path(__file__).resolve().parents[1]
REPO = "rheeloaded/paperpull"
WORKFLOW = "build-windows.yml"
WORKFLOW_PATH = ".github/workflows/build-windows.yml"
AGENT_SOURCE = HERE / "packaging" / "windows_signing"
AGENT_FILES = ("common.ps1", "handoff.cmd", "handoff.ps1", "sign.ps1", "install.ps1", "files.txt", "signer.json")
# A ref named like a release tag. A branch such as validate-signing is not.
TAG_LIKE = re.compile(r"v\d+\.\d+\.\d+")
SSH_HOST = os.environ.get("PAPERPULL_SIGNING_HOST", "dell-signing")
AGENT_DIR = r"%LOCALAPPDATA%\PaperPull-Signing\agent"
# The PC's SSH shell is cmd. Quoted, as the first word, so a profile folder
# with a space in its name still finds it (tried on the signing PC).
HANDOFF = '"' + AGENT_DIR + r'\handoff.cmd"'
# Seconds between looks at a job's status. Each look reads status.json and
# nothing else, so it can never raise a SimplySign prompt.
POLL = 45
STATUS_BAD_READS = 5  # unreadable status answers in a row that stop a wait
WAIT_LIMIT = 2 * 60 * 60 + 10 * 60
QUEUED_TOO_LONG = 3 * 60
ZIP_TIME = (2020, 1, 1, 0, 0, 0)


class Stop(Exception):
    """A failure. The job stops and says why."""


class StillWaiting(Exception):
    """SimplySign was not back within the wait. Not a failure."""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_json(path: Path, data) -> None:
    # A name of its own for each save, so two saves at once never take each
    # other's half-written file.
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def fixed_files(text: str) -> list:
    return [line.strip() for line in text.splitlines() if line.strip()]


def job_id(version: str, run: int, commit: str, mode: str = "release") -> str:
    """A job's name on the signing PC. A rehearsal's never meets a
    release's, so a release of a tag rehearsed before starts clean."""
    return "%s-%s-%d-%s" % (mode, version, run, commit[:12])


def phase_word(job: dict) -> str:
    """The phase as the signing PC names its folder, 1, or 2 and the
    package run, so a second package run of one stage is its own job."""
    return "1" if job["phase"] == 1 else "2-%d" % job["package_run"]


def draft_name(version: str, run: int, rehearsal: bool) -> str:
    return "%s-%s-%d" % ("signing-rehearsal" if rehearsal else "windows-signing", version, run)


def windows_files(version: str) -> dict:
    return {"setup": "PaperPull-%s-setup.exe" % version, "zip": "PaperPull-%s.zip" % version,
            "msix": "PaperPull-%s.msix" % version}


# -- what may be signed --------------------------------------------------------------

def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 10 ** 20


def check_job(job, files: list) -> str | None:
    """Why a job.json may not be signed, or None. The agent's Test-Job
    (packaging/windows_signing/common.ps1) asks the same, and
    packaging/windows_signing/tests/job_cases.json holds both to it."""
    if not isinstance(job, dict):
        return "job.json is not an object"
    allowed = ["kind", "job_id", "mode", "version", "commit", "run_id", "phase", "files"]
    if job.get("phase") == 2 and type(job.get("phase")) is int:
        allowed.append("package_run")
    for k in job:
        if k not in allowed:
            return "job.json holds %s, which a job does not" % k
    for k in allowed:
        if k not in job:
            return "job.json has no %s" % k
    if job["kind"] != "paperpull-signing-job":
        return "job.json is not a signing job"
    if job["mode"] not in ("release", "rehearsal"):
        return "the mode is not release or rehearsal"
    if not isinstance(job["version"], str) or not re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", job["version"], re.A):
        return "the version is not N.N.N"
    if not isinstance(job["commit"], str) or not re.fullmatch(r"[0-9a-f]{40}", job["commit"]):
        return "the commit is not 40 hex digits"
    if not _is_count(job["run_id"]):
        return "the run id is not a number"
    if type(job["phase"]) is not int or job["phase"] not in (1, 2):
        return "the phase is not 1 or 2"
    want_id = job_id(job["version"], job["run_id"], job["commit"], job["mode"])
    if job["job_id"] != want_id:
        return "the job id is not %s" % want_id
    if job["phase"] == 2 and not _is_count(job["package_run"]):
        return "the package run id is not a number"
    if not isinstance(job["files"], list):
        return "files is not a list"
    want = files if job["phase"] == 1 else ["PaperPull-%s-setup.exe" % job["version"]]
    if len(job["files"]) != len(want):
        return "files lists %d, not %d" % (len(job["files"]), len(want))
    for i, (f, path) in enumerate(zip(job["files"], want)):
        if not isinstance(f, dict):
            return "file %d is not an object" % i
        if sorted(f) != ["path", "sha256"]:
            return "file %d is not a path and a sha256" % i
        if f["path"] != path:
            return "file %d is not %s" % (i, path)
        if not isinstance(f["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", f["sha256"]):
            return "the sha256 of %s is not 64 hex digits" % path
    return None


def check_manifest(manifest, files: list, *, version: str, commit: str, run: int, ref: str) -> dict:
    """The stage run's manifest, held to the run it came from. {path:
    sha256} of the files to sign."""
    if not isinstance(manifest, dict) or manifest.get("kind") != "paperpull-windows-stage":
        raise Stop("the manifest is not a stage manifest")
    said = {k: manifest.get(k) for k in ("version", "commit", "run_id", "ref")}
    # A stage run started before the tag went by its full name says it bare,
    # and is the same tag, its commit held to the same one.
    if ref.startswith("refs/tags/") and said["ref"] == ref[len("refs/tags/"):]:
        said["ref"] = ref
    if said != {"version": version, "commit": commit, "run_id": run, "ref": ref}:
        raise Stop("the manifest is for %s, and this is %s" % (
            said, {"version": version, "commit": commit, "run_id": run, "ref": ref}))
    listed = manifest.get("files") or []
    if [f.get("path") for f in listed] != files:
        raise Stop("the manifest lists other files to sign than packaging/windows_signing/files.txt")
    staged = {f.get("path"): f.get("sha256") for f in manifest.get("stage") or []}
    out = {}
    for f in listed:
        if staged.get(f["path"]) != f["sha256"]:
            raise Stop("%s to sign is not the file the stage holds" % f["path"])
        out[f["path"]] = f["sha256"]
    return out


def check_unsigned(folder: Path, want: dict) -> None:
    """The stage run's files to sign, exactly the manifest's, by SHA-256."""
    have = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    if have != sorted(rel.replace("\\", "/") for rel in want):
        raise Stop("the files to sign that came down are not the manifest's list")
    for rel, digest in want.items():
        if sha256_file(folder / rel.replace("\\", "/")) != digest:
            raise Stop("%s is not the file the manifest names" % rel)


def check_signed_files(unsigned: dict, signed: dict, pin: dict) -> dict:
    """{name: what authenticode.check_signed found} for every file, each
    the matching unsigned file signed as pinned. Raises Stop."""
    import authenticode   # here, so check-record runs without cryptography
    if sorted(unsigned) != sorted(signed):
        raise Stop("the signed files are not the files sent")
    found = {}
    for name in unsigned:
        try:
            found[name] = authenticode.check_signed(unsigned[name], signed[name], pin)
        except authenticode.NotSigned as e:
            raise Stop("%s came back wrong, %s" % (name, e))
        found[name].update(sha256=sha256(unsigned[name]), signed_sha256=sha256(signed[name]))
    return found


def check_fetched(archive: bytes, job: bytes, files: list) -> dict:
    """The signing PC's answer to fetch. {path: bytes} of the signed files,
    once the archive holds exactly them, the job.json that was sent and
    the status saying signed."""
    try:
        z = zipfile.ZipFile(io.BytesIO(archive))
    except zipfile.BadZipFile:
        raise Stop("the signed files did not come back as a zip")
    names = z.namelist()
    want = ["files/" + f.replace("\\", "/") for f in files] + ["status.json", "job.json"]
    if sorted(names) != sorted(want) or len(set(names)) != len(names):
        raise Stop("the signed archive holds %s, not the files sent" % ", ".join(sorted(set(names) ^ set(want))))
    if z.read("job.json") != job:
        raise Stop("the signed archive is for another job.json")
    status = json.loads(z.read("status.json").decode("utf-8-sig"))
    if status.get("state") != "signed":
        raise Stop("the signing PC says the job is %s" % status.get("state"))
    return {f: z.read("files/" + f.replace("\\", "/")) for f in files}


def _zip_members(path: Path, prefix: str, unquote: bool) -> dict:
    out = {}
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            name = urllib.parse.unquote(info.filename) if unquote else info.filename
            if name.startswith(prefix):
                out[name[len(prefix):]] = info.filename
    return out


def check_package(folder: Path, version: str, signed: dict) -> dict:
    """The package run's files. The installer is unsigned and the zip and
    MSIX each hold every signed file, byte for byte. {name: sha256}."""
    names = windows_files(version)
    sums = {}
    for line in (folder / "package-SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        if line.strip():
            digest, name = line.split("  ", 1)
            sums[name.strip()] = digest.strip()
    if sorted(sums) != sorted(names.values()):
        raise Stop("the package run made %s" % ", ".join(sorted(sums)))
    have = sorted(p.name for p in folder.iterdir() if p.is_file())
    if have != sorted(list(names.values()) + ["package-SHA256SUMS.txt"]):
        raise Stop("the package run's files are %s" % ", ".join(have))
    for name, digest in sums.items():
        if sha256_file(folder / name) != digest:
            raise Stop("%s is not the file the package run made" % name)
    import authenticode
    if authenticode.pe_layout((folder / names["setup"]).read_bytes())[3]:
        raise Stop("the installer came out of the package run already signed")
    for kind, prefix, unquote in (("zip", "PaperPull/", False), ("msix", "", True)):
        members = _zip_members(folder / names[kind], prefix, unquote)
        with zipfile.ZipFile(folder / names[kind]) as z:
            for rel, digest in signed.items():
                entry = members.get(rel.replace("\\", "/"))
                if entry is None:
                    raise Stop("%s holds no %s" % (names[kind], rel))
                if sha256(z.read(entry)) != digest:
                    raise Stop("%s in %s is not the signed file" % (rel, names[kind]))
    return sums


def shown(path: Path, root: Path = None) -> str:
    """path as a message shows it: from the checkout's root, never the
    absolute path, which names the maintainer's own folders."""
    root = root or HERE
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).name


_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")


def _evidence(what: str, entry, pin: dict) -> None:
    """One file's signing evidence in a record: the pinned signer, a
    timestamp and its authority, the SHA-256 before and after."""
    if not isinstance(entry, dict):
        raise Stop("record.json holds no signing evidence for %s" % what)
    for k in ("thumbprint", "subject", "issuer"):
        if entry.get(k) != pin[k]:
            raise Stop("record.json says %s was signed with %s %s, not the pinned one" % (what, k, entry.get(k)))
    if not _TIME.fullmatch(str(entry.get("timestamp", ""))) \
            or not str(entry.get("timestamp_by", "")).endswith(pin.get("timestamp_subject_end", "")) \
            or not entry.get("timestamp_by"):
        raise Stop("record.json holds no timestamp for %s" % what)
    for k in ("sha256", "signed_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(entry.get(k, ""))):
            raise Stop("record.json holds no %s for %s" % (k, what))


def check_record(final: Path, version: str, commit: str, ref: str = "", rehearsal: bool = False,
                 agent: Path = None) -> dict:
    """_check_record, with a file of the record that is missing or cannot
    be read said by its name alone, never its path. Raises Stop."""
    try:
        return _check_record(final, version, commit, ref, rehearsal, agent)
    except Stop:
        raise
    except OSError as e:
        raise Stop("%s is missing or cannot be read" % (Path(e.filename).name if e.filename else "a file of the record"))
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as e:
        raise Stop("the signing record is not in the shape it should be (%s)" % type(e).__name__)


def _check_record(final: Path, version: str, commit: str, ref: str = "", rehearsal: bool = False,
                  agent: Path = None) -> dict:
    """The signing record tools/release.sh takes the Windows files from,
    held to the tag's commit. A rehearsal's record passes only when its
    branch is named, or for the tag when rehearsal is asked. It must hold
    the signing evidence of the 30 files on the list and of the installer,
    by the certificate pinned in agent/signer.json. The zip must hold
    exactly those 30 signed files and this version's VERSION, and the
    installer's own signature is checked again, so without cryptography
    nothing passes. Raises Stop."""
    ref = ref or "v" + version
    rehearsal = rehearsal or ref != "v" + version
    agent = Path(agent or AGENT_SOURCE)
    try:
        record = read_json(final / "record.json")
    except (OSError, ValueError):
        raise Stop("no readable record.json in %s" % shown(final))
    if record.get("kind") != "paperpull-windows-signing-record":
        raise Stop("record.json is not a signing record")
    if record.get("rehearsal") is not rehearsal or record.get("ref") != ref \
            or record.get("version") != version:
        raise Stop("record.json is for %s at %s%s, not %s at %s" % (
            record.get("version"), record.get("ref"), ", a rehearsal" if record.get("rehearsal") else "",
            version, ref))
    if record.get("commit") != commit:
        raise Stop("record.json is for commit %s, and %s is %s" % (record.get("commit"), ref, commit))
    if not rehearsal and record.get("workflow_ref") != "main":
        raise Stop("record.json was made by the workflow on %s, not main, so it is a rehearsal"
                   % record.get("workflow_ref"))
    names = windows_files(version)
    files = record.get("files") or {}
    if sorted(files) != sorted(names.values()):
        raise Stop("record.json names %s" % ", ".join(sorted(files)))
    sums = {}
    for line in (final / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        if line.strip():
            digest, name = line.split("  ", 1)
            sums[name] = digest
    if sums != files:
        raise Stop("SHA256SUMS.txt and record.json disagree")
    for name, digest in files.items():
        if not (final / name).is_file() or sha256_file(final / name) != digest:
            raise Stop("%s is not the file record.json names" % name)
    pin = read_json(agent / "signer.json")
    listed = fixed_files((agent / "files.txt").read_text(encoding="ascii"))
    if record.get("signer") != {k: pin[k] for k in ("thumbprint", "subject", "issuer")}:
        raise Stop("record.json names no signer, or not the pinned one")
    signed = record.get("signed")
    if not isinstance(signed, dict) or sorted(signed) != sorted(listed):
        raise Stop("record.json holds no signing evidence for the %d files on the list" % len(listed))
    for name in listed:
        _evidence(name, signed[name], pin)
    setup = names["setup"]
    _evidence(setup, record.get("installer"), pin)
    if record["installer"]["signed_sha256"] != files[setup]:
        raise Stop("record.json's installer evidence is for another file than %s" % setup)
    try:
        import authenticode
    except ImportError as e:
        raise Stop("the signatures cannot be checked without cryptography (%s). Install it for "
                   "this Python, pip install cryptography, and run this again" % e)
    _check_zip(final / names["zip"], version, signed, pin, stage_files(final, record))
    installer = (final / setup).read_bytes()
    try:
        found = authenticode.check_signature(installer, pin)
        said = authenticode.product_version(installer)
    except authenticode.NotSigned as e:
        raise Stop("%s is not signed as pinned, %s" % (setup, e))
    if found["timestamp"] != record["installer"]["timestamp"]:
        raise Stop("%s carries another timestamp than record.json says" % setup)
    # Its own signed version resource, which the updater holds it to as well,
    # so an installer of another version renamed is never taken.
    if said != version:
        raise Stop("%s says it is version %s, not %s" % (setup, said, version))
    return record


def stage_files(final: Path, record: dict) -> dict:
    """{path: sha256} of every file the stage run staged, from its manifest,
    which sign keeps beside the record (stage-manifest.json, or the job's
    unsigned/manifest.json for a record made before it did). Raises Stop."""
    for at in (final / "stage-manifest.json", final.parent / "unsigned" / "manifest.json"):
        if at.is_file():
            break
    else:
        raise Stop("no stage manifest beside record.json, so the zip cannot be held to the stage")
    try:
        manifest = read_json(at)
    except (OSError, ValueError):
        raise Stop("the stage manifest cannot be read")
    if manifest.get("kind") != "paperpull-windows-stage" or manifest.get("version") != record.get("version") \
            or manifest.get("commit") != record.get("commit") or manifest.get("run_id") != record.get("stage_run"):
        raise Stop("the stage manifest is for %s at %s from run %s, not the record's"
                   % (manifest.get("version"), manifest.get("commit"), manifest.get("run_id")))
    stage = {}
    for f in manifest.get("stage") or []:
        path = str(f.get("path", "")).replace("\\", "/")
        if not path or not re.fullmatch(r"[0-9a-f]{64}", str(f.get("sha256", ""))) or path in stage:
            raise Stop("the stage manifest lists a file twice or without its SHA-256")
        stage[path] = f["sha256"]
    if not stage:
        raise Stop("the stage manifest lists no files")
    return stage


def _check_zip(path: Path, version: str, signed: dict, pin: dict, stage: dict) -> None:
    """The portable zip holds exactly the files the stage run staged, under
    PaperPull/, each the stage's own but for the signed ones, which are as
    the record says they were signed, each signed as pinned and timestamped
    when read from the zip itself, and is this version's. Exactly the
    stage, not a few trees, since the stage manifest names every file and
    its SHA-256 already, and the check costs one read of the zip."""
    import authenticode
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            if len(set(names)) != len(names):
                raise Stop("%s holds a name twice" % path.name)
            members = _zip_members(path, "PaperPull/", False)
            files = {name for name in names if not name.endswith("/")}
            if any(not name.startswith("PaperPull/") for name in files):
                raise Stop("%s holds files outside PaperPull/" % path.name)
            listed = {rel.replace("\\", "/") for rel in signed}
            have = {name[len("PaperPull/"):] for name in files}
            if have != set(stage):
                gone, extra = sorted(set(stage) - have), sorted(have - set(stage))
                raise Stop("%s is not the stage. It lacks %d files%s and adds %d%s" % (
                    path.name, len(gone), " (%s)" % ", ".join(gone[:3]) if gone else "",
                    len(extra), " (%s)" % ", ".join(extra[:3]) if extra else ""))
            if not listed <= set(stage):
                raise Stop("the stage manifest lacks a file on the list to sign")
            for rel in sorted(set(stage) - listed):
                if sha256(z.read(members[rel])) != stage[rel]:
                    raise Stop("%s in %s is not the stage's file" % (rel, path.name))
            for rel, digest in signed.items():
                # The stage's own file is the one the record says was sent.
                if stage[rel.replace("\\", "/")] != digest.get("sha256"):
                    raise Stop("the stage manifest and record.json disagree on %s before it was signed" % rel)
                entry = members.get(rel.replace("\\", "/"))
                if entry is None:
                    raise Stop("%s holds no %s" % (path.name, rel))
                data = z.read(entry)
                if sha256(data) != digest["signed_sha256"]:
                    raise Stop("%s in %s is not the file record.json says was signed" % (rel, path.name))
                try:
                    found = authenticode.check_signature(data, pin)
                except authenticode.NotSigned as e:
                    raise Stop("%s in %s is not signed as pinned, %s" % (rel, path.name, e))
                if found["timestamp"] != digest["timestamp"]:
                    raise Stop("%s in %s carries another timestamp than record.json says" % (rel, path.name))
            if "VERSION" not in members or z.read(members["VERSION"]).decode("utf-8", "replace").strip() != version:
                raise Stop("%s is not %s by its VERSION" % (path.name, version))
    except (zipfile.BadZipFile, OSError) as e:
        raise Stop("%s cannot be read as a zip, %s" % (path.name, e))


def deterministic_zip(entries: dict) -> bytes:
    """A zip of {name: bytes}, the same bytes for the same files."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            z.writestr(info, entries[name])
    return buf.getvalue()


# How far GitHub's clock and this one may differ, in seconds.
CLOCK_SLACK = 60


def created(run: dict) -> float:
    """When gh says a run was created, as a time, or never."""
    try:
        return datetime.datetime.fromisoformat(str(run.get("createdAt")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("-inf")


def json_pages(text: str) -> list:
    """gh api --paginate's output, one JSON array a page written one after
    another (gh 2.45 has no --slurp), as one list."""
    decoder, out, at = json.JSONDecoder(), [], 0
    while True:
        while at < len(text) and text[at].isspace():
            at += 1
        if at >= len(text):
            return out
        page, at = decoder.raw_decode(text, at)
        if not isinstance(page, list):
            raise Stop("gh api gave a page that is not a list")
        out.extend(page)


def run_title(mode: str, ref: str, job: str) -> str:
    """The name the workflow gives a run it was started with job_id (its
    run-name)."""
    return "Windows package, %s of %s for signing job %s" % (mode, ref, job)


def pick_stage_run(runs: list, ref: str, workflow_ref: str) -> tuple[str, int | None]:
    """("take", id), ("wait", id) or ("none", None) among gh's list of the
    workflow's runs: the newest stage run, named so by the workflow, of
    this ref, started by hand on workflow_ref, that has not failed. Never a
    run a pull request or a push started, whose name and branch anyone
    with a fork can choose. Signing.check_run then asks GitHub who started
    it and from where, and the manifest which commit it built."""
    mine = stage_candidates(runs, ref, workflow_ref)
    if not mine:
        return "none", None
    newest = mine[0]
    return ("take" if newest.get("status") == "completed" else "wait"), int(newest["databaseId"])


def stage_candidates(runs: list, ref: str, workflow_ref: str) -> list:
    """pick_stage_run's runs, every one, newest first."""
    mine = [r for r in runs if r.get("headBranch") == workflow_ref and r.get("event") == "workflow_dispatch"
            and str(r.get("displayTitle", "")).startswith(run_title("stage", ref, ""))
            and (r.get("status") != "completed" or r.get("conclusion") == "success")]
    return sorted(mine, key=lambda r: -int(r["databaseId"]))


# -- the world outside ---------------------------------------------------------------

class World:
    """gh, ssh and the clock. Tests replace it."""

    def gh(self, *args: str, timeout: int = 600) -> str:
        # Never the command line in what is said, which can name local paths.
        verb = " ".join(a for a in args[:2] if not a.startswith("-"))
        try:
            p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise Stop("gh %s timed out after %d s" % (verb, timeout))
        except OSError:
            raise Stop("gh could not be run")
        if p.returncode != 0:
            # gh's own words can name any path or account, so only its code.
            raise Stop("gh %s failed, exit %d" % (verb, p.returncode))
        return p.stdout

    def ssh(self, words: list, data: bytes = b"", timeout: int = 300) -> tuple[int, bytes]:
        # Fixed words only. A timeout's own text is the whole command line,
        # with the destination in it, and ssh's words can name anything.
        try:
            p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=20", SSH_HOST,
                                HANDOFF + " " + " ".join(words)],
                               input=data, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ConnectionError("ssh to the signing PC timed out after %d s" % timeout)
        except OSError:
            raise ConnectionError("ssh could not be run")
        if p.returncode not in (0, 2):
            raise ConnectionError("ssh to the signing PC failed, exit %d" % p.returncode)
        return p.returncode, p.stdout

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def now(self) -> float:
        return time.time()

    def say(self, text: str) -> None:
        print(text, flush=True)

    def notify(self, command: str, message: str) -> None:
        """Runs the maintainer's notifier with message as its one argument,
        no shell between, so nothing in the message is ever run. A notifier
        that fails is said and otherwise ignored."""
        # Never the command or its error's text, which may hold a token.
        try:
            p = subprocess.run(command_words(command) + [message], capture_output=True, timeout=60)
            if p.returncode != 0:
                self.say("the notify command exited %d" % p.returncode)
        except subprocess.TimeoutExpired:
            self.say("the notify command timed out after 60 s")
        except ValueError:
            self.say("the notify command did not run, it is not words or a JSON list of words")
        except OSError:
            self.say("the notify command could not be run")


def command_words(command: str, windows: bool = os.name == "nt") -> list:
    """The notify command's words. A JSON list is taken as it is. Otherwise
    it is split as this system's shell would, so on Windows a backslash is a
    backslash and double quotes group only whole words. A quoted value
    inside a word, --title="two words", takes the JSON form."""
    if command.lstrip().startswith("["):
        words = json.loads(command)
        if not isinstance(words, list) or not words or not all(isinstance(w, str) for w in words):
            raise ValueError("the notify command's JSON is not a list of words")
        return words
    if not windows:
        return shlex.split(command)
    return [w[1:-1] if len(w) >= 2 and w[0] == w[-1] == '"' else w for w in shlex.split(command, posix=False)]


class Signing:
    """One version's signing. ref is what is built, the tag v<version> for a
    release, an earlier release's included. The workflow's runs are started
    on workflow_ref, main unless it is a rehearsal of the workflow itself,
    and build ref with ref's own code. A rehearsal is anything but the tag
    built by main's workflow, or the tag when asked, and is never released."""

    def __init__(self, world: World, version: str, ref: str, root: Path = HERE,
                 workflow_ref: str = "main", rehearsal: bool = False):
        self.w = world
        self.version = version
        self.ref = ref
        # What the workflow checks out. A tag by its full name, so a branch
        # that happens to be named like one is never taken for it.
        self.build_ref = "refs/tags/" + ref if TAG_LIKE.fullmatch(ref) else ref
        self.workflow_ref = workflow_ref
        # Another branch's workflow builds with packaging steps nobody has
        # reviewed onto main, so what it makes is a rehearsal, whatever ref.
        self.rehearsal = rehearsal or ref != "v" + version or workflow_ref != "main"
        self.root = root
        self.dir = root / ".release" / "windows-signing" / (("rehearsal-" if self.rehearsal else "") + version)
        self.pin = read_json(AGENT_SOURCE / "signer.json")
        self.waiting_said = False
        self.retry = False
        self.held = set()
        self.notify_command = ""
        self.mode = "rehearsal" if self.rehearsal else "release"

    # state ---------------------------------------------------------------------

    def load(self) -> dict:
        at = self.dir / "state.json"
        return read_json(at) if at.is_file() else {}

    def save(self, state: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        write_json(self.dir / "state.json", state)

    # GitHub --------------------------------------------------------------------

    def api(self, path: str):
        return json.loads(self.w.gh("api", "repos/%s/%s" % (REPO, path)))

    def resolve(self) -> str:
        if self.build_ref.startswith("refs/tags/"):
            commit = self.tag_commit()
        else:
            commit = self.api("commits/" + urllib.parse.quote(self.ref, safe=""))["sha"]
        content = self.api("contents/VERSION?ref=" + commit)
        said = base64.b64decode(content["content"]).decode("utf-8").strip()
        if said != self.version:
            raise Stop("VERSION at %s says %s, not %s" % (commit, said, self.version))
        if TAG_LIKE.match(self.ref):
            local = subprocess.run(["git", "-C", str(self.root), "rev-parse", "--verify", "--quiet",
                                    "refs/tags/%s^{commit}" % self.ref], capture_output=True, text=True)
            if local.returncode == 0 and local.stdout.strip() != commit:
                raise Stop("%s is %s here and %s on GitHub" % (self.ref, local.stdout.strip(), commit))
        return commit

    def tag_commit(self) -> str:
        """The commit GitHub's tag self.ref names, through the tag itself,
        never a branch of the same name. Raises Stop when there is none."""
        try:
            obj = self.api("git/ref/tags/" + urllib.parse.quote(self.ref, safe=""))["object"]
            # An annotated tag, or a tag of one, up to five deep.
            for depth in range(6):
                if obj.get("type") == "commit":
                    return obj["sha"]
                if obj.get("type") != "tag" or depth == 5:
                    break
                obj = self.api("git/tags/" + obj["sha"])["object"]
        except (Stop, KeyError, TypeError, AttributeError):
            pass
        raise Stop("GitHub has no tag %s naming a commit, or it could not be read. A release signs its tag "
                   "once it is pushed" % self.ref)

    def me(self) -> str:
        if not getattr(self, "_me", None):
            self._me = self.api_root("user")["login"]
        return self._me

    def api_root(self, path: str):
        return json.loads(self.w.gh("api", path))

    def check_run(self, run: int) -> dict:
        """The run, once GitHub says it is this workflow, in this
        repository, started by hand by whoever this gh is signed in as, on
        workflow_ref from a commit that branch holds. A run from a fork or
        a pull request, whatever its name and branch, is refused."""
        r = self.api("actions/runs/%d" % run)
        if r.get("path") != WORKFLOW_PATH or r.get("head_branch") != self.workflow_ref:
            raise Stop("run %d is %s on %s, not this workflow on %s" % (
                run, r.get("path"), r.get("head_branch"), self.workflow_ref))
        if r.get("event") != "workflow_dispatch":
            raise Stop("run %d was started by %s, not by hand" % (run, r.get("event")))
        for key in ("repository", "head_repository"):
            if (r.get(key) or {}).get("full_name") != REPO:
                raise Stop("run %d's %s is %s, not %s" % (run, key.replace("_", " "),
                                                          (r.get(key) or {}).get("full_name"), REPO))
        # actor dispatched it and triggering_actor started this attempt of
        # it. A rerun by one maintainer of another's dispatch has both, so
        # both must be whoever this gh is signed in as, on every attempt.
        actor = (r.get("actor") or {}).get("login")
        trigger = (r.get("triggering_actor") or {}).get("login")
        if actor != self.me() or trigger != self.me():
            raise Stop("run %d was started by %s, its attempt %s by %s, and this is %s" % (
                run, actor, r.get("run_attempt") or 1, trigger, self.me()))
        sha = r.get("head_sha") or ""
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise Stop("run %d names no commit" % run)
        if sha not in self.held:
            compare = self.api("compare/%s...%s" % (sha, urllib.parse.quote(self.workflow_ref, safe="")))
            if compare.get("status") not in ("identical", "ahead"):
                raise Stop("run %d ran %s, which %s does not hold" % (run, sha, self.workflow_ref))
            self.held.add(sha)
        return r

    def wait_run(self, run: int, what: str, any_end: bool = False) -> dict:
        said = False
        while True:
            r = self.check_run(run)
            if r.get("status") == "completed":
                if r.get("conclusion") != "success" and not any_end:
                    raise Stop("%s run %d ended %s, https://github.com/%s/actions/runs/%d"
                               % (what, run, r.get("conclusion"), REPO, run))
                return r
            if not said:
                self.w.say("waiting for %s run %d, https://github.com/%s/actions/runs/%d" % (what, run, REPO, run))
                said = True
            self.w.sleep(30)

    def runs(self) -> list:
        return json.loads(self.w.gh("run", "list", "-R", REPO, "--workflow", WORKFLOW, "--branch",
                                    self.workflow_ref, "--limit", "100", "--json",
                                    "databaseId,headSha,headBranch,event,status,conclusion,displayTitle,createdAt"))

    def dispatch(self, mode: str, label: str, *fields: str) -> int:
        """Starts a run and finds it by its name, which holds a nonce of
        this start alone, among runs created since, so a run started before
        under the same job, a failed one included, is never taken for it."""
        nonce = "%s.%d.%s" % (label, int(self.w.now()), os.urandom(3).hex())
        title = run_title(mode, self.build_ref, nonce)
        started = self.w.now()
        args = ["workflow", "run", WORKFLOW, "-R", REPO, "--ref", self.workflow_ref, "-f", "build_ref=" + self.build_ref,
                "-f", "mode=" + mode, "-f", "job_id=" + nonce]
        for f in fields:
            args += ["-f", f]
        self.w.gh(*args)
        for _ in range(40):
            self.w.sleep(6)
            for r in self.runs():
                if r.get("displayTitle") == title and r.get("headBranch") == self.workflow_ref \
                        and created(r) >= started - CLOCK_SLACK:
                    return int(r["databaseId"])
        raise Stop("the run started as %r did not show up" % title)

    def stage_run(self, state: dict, commit: str) -> int:
        """The stage run of this commit, its files to sign downloaded into
        unsigned/. A run taken by its name that built another commit, a
        branch's before it moved, is never kept; a new one is started."""
        if state.get("stage_run"):
            run = int(state["stage_run"])
            self.wait_run(run, "stage")
            # The package run builds from this stage's files at GitHub. Gone,
            # no package run can, and the files signed so far are this
            # stage's, so the job starts over rather than fail every retry.
            if not state.get("package_checked") and not self.has_files_to_sign(run, "PaperPull-stage") \
                    and not self.package_done(state):
                raise Stop("stage run %d's files have expired at GitHub, and the files signed so far are that "
                           "stage's. Move %s aside and run this again to start over"
                           % (run, shown(self.dir, self.root)))
            return run
        # The newest stage run GitHub says this account started here, on the
        # branch. One someone else started or reran is passed over, never
        # stopped at, so the next command does not find it again.
        verdict, run = "none", None
        for candidate in stage_candidates(self.runs(), self.build_ref, self.workflow_ref):
            try:
                self.check_run(int(candidate["databaseId"]))
            except Stop as e:
                self.w.say("passing over %s" % e)
                continue
            verdict, run = "take", int(candidate["databaseId"])
            break
        built = None
        for _ in range(2):
            if verdict == "none":
                run = self.dispatch("stage", "stage-%s-%s" % (self.version, commit[:12]))
                self.w.say("started stage run %d" % run)
            r = self.wait_run(run, "stage")
            unsigned_dir = self.dir / "unsigned"
            shutil.rmtree(unsigned_dir, ignore_errors=True)
            if not self.has_files_to_sign(run, "PaperPull-stage"):
                # GitHub expires a run's files after a while. A run picked
                # by its name that has none left is of no use, and picking
                # it again would find it again.
                self.w.say("stage run %d has no files to sign left. Starting a new one" % run)
                verdict, built = "none", None
                continue
            self.w.gh("run", "download", str(run), "-R", REPO, "-n", "PaperPull-to-sign", "-D", str(unsigned_dir))
            try:
                built = read_json(unsigned_dir / "manifest.json").get("commit")
            except (OSError, ValueError, AttributeError):
                built = None
            if built == commit:
                state["stage_run"] = run
                state["stage_workflow_commit"] = r.get("head_sha")
                self.save(state)
                return run
            shutil.rmtree(unsigned_dir, ignore_errors=True)
            self.w.say("stage run %d built %s, and %s is %s now. Starting a new one" % (run, built, self.ref, commit))
            verdict = "none"
        if built is None:
            raise Stop("stage run %d has no files to sign" % run)
        raise Stop("stage run %d built %s, not %s" % (run, built, commit))

    def package_done(self, state: dict) -> bool:
        """Whether the saved package run succeeded and its package is still
        at GitHub, which is all that is left to take from the stage."""
        if not state.get("package_run"):
            return False
        run = int(state["package_run"])
        r = self.check_run(run)
        if r.get("status") != "completed" or r.get("conclusion") != "success":
            return False
        listed = self.api("actions/runs/%d/artifacts?per_page=100" % run).get("artifacts") or []
        return any(a.get("name") == "PaperPull-signed-stage-package" and not a.get("expired") for a in listed)

    def has_files_to_sign(self, run: int, *also: str) -> bool:
        """Whether the stage run's files to sign, and any other of its
        artifacts named, are still at GitHub."""
        listed = self.api("actions/runs/%d/artifacts?per_page=100" % run).get("artifacts") or []
        kept = {a.get("name") for a in listed if not a.get("expired")}
        return {"PaperPull-to-sign", *also} <= kept

    # the signing PC ------------------------------------------------------------

    def call(self, words: list, data: bytes = b"", timeout: int = 300) -> bytes:
        tries = 0
        while True:
            try:
                code, out = self.w.ssh(words, data, timeout)
            except (ConnectionError, subprocess.TimeoutExpired, OSError) as e:
                # World.ssh says ConnectionError in fixed or redacted words.
                why = str(e) if isinstance(e, ConnectionError) else type(e).__name__
                tries += 1
                if tries >= 10:
                    raise Stop("the signing PC did not answer %s, %s" % (words[0], why))
                self.w.say("the signing PC did not answer %s (%s), trying again" % (words[0], why))
                self.w.sleep(30)
                continue
            if code == 2:
                try:
                    why = json.loads(out.decode("utf-8-sig")).get("error")
                except (ValueError, AttributeError):
                    why = "with an answer that is not JSON"
                raise Stop("the signing PC refused %s, %s" % (words[0], why))
            return out

    def check_agent(self) -> dict:
        said = json.loads(self.call(["version"], timeout=120).decode("utf-8-sig"))
        want = {name: sha256(data) for name, data in agent_files("HEAD").items()}
        have = {k: v for k, v in (said.get("agent") or {}).items() if k != "agent.sha256"}
        if have != want:
            raise Stop("the signing PC's agent is not this checkout's packaging/windows_signing. "
                       "Run: python tools/windows_sign.py install-agent")
        if said.get("task") in (None, "missing") or not said.get("signtool"):
            raise Stop("the signing PC has no task or no signtool, %s" % said)
        return want

    def sign_phase(self, state: dict, key: str, job: dict, unsigned: dict) -> dict:
        """Phase 1 or 2 of the job, sent, waited for, fetched and checked.
        {path: what was found} of the signed files, saved under
        <dir>/<key>, which a later run checks again rather than asks for."""
        names = [f["path"] for f in job["files"]]
        job_bytes = json.dumps(job, indent=2, sort_keys=True).encode("utf-8")
        out_dir = self.dir / key
        if state.get(key, {}).get("done"):
            signed = {n: (out_dir / n.replace("\\", "/")).read_bytes() for n in names}
            return check_signed_files(unsigned, signed, self.pin)
        words = [job["job_id"], phase_word(job)]
        archive = deterministic_zip(dict({"job.json": job_bytes},
                                         **{"files/" + n.replace("\\", "/"): unsigned[n] for n in names}))
        # In lines, which findstr on the signing PC reads (handoff.cmd).
        answer = json.loads(self.call(["submit"] + words, base64.encodebytes(archive)).decode("utf-8-sig"))
        self.w.say("sent %d files to the signing PC as %s phase %d, %s"
                   % (len(names), job["job_id"], job["phase"], answer.get("state")))
        self.wait_signed(words, answer)
        fetched = base64.b64decode(self.call(["fetch"] + words, timeout=600))
        signed = check_fetched(fetched, job_bytes, names)
        found = check_signed_files(unsigned, signed, self.pin)
        for n, data in signed.items():
            at = out_dir / n.replace("\\", "/")
            at.parent.mkdir(parents=True, exist_ok=True)
            at.write_bytes(data)
        state[key] = {"done": True, "job": job}
        self.save(state)
        self.w.say("phase %d signed and checked, %d files" % (job["phase"], len(names)))
        return found

    def wait_signed(self, words: list, status: dict) -> None:
        started = self.w.now()
        queued_since = None
        retried = False
        while True:
            state = status.get("state", "")
            if state == "signed":
                return
            if state.startswith("failed:"):
                if self.retry and not retried and state.startswith(("failed:signtool", "failed:error")):
                    self.w.say("the signing PC failed the job, %s. Trying it again" % state[len("failed:"):])
                    status = json.loads(self.call(["retry"] + words).decode("utf-8-sig"))
                    retried = True
                    continue
                raise Stop("the signing PC failed the job, %s" % state[len("failed:"):])
            if state == "absent":
                raise Stop("the signing PC has no such job")
            if state == "waiting_for_simplysign":
                self.waiting("SimplySign on the signing PC is not answering (%s). Sign in to SimplySign "
                             "Desktop there; the job goes on by itself" % status.get("reason", ""), words)
                if status.get("wait_expired"):
                    if retried:
                        raise StillWaiting("SimplySign did not answer within two hours. Run this again to go on")
                    status = json.loads(self.call(["retry"] + words).decode("utf-8-sig"))
                    retried = True
                    continue
            stuck = False
            if state == "queued":
                queued_since = self.w.now() if queued_since is None else queued_since
                stuck = self.w.now() - queued_since > QUEUED_TOO_LONG and status.get("task") != "Running"
                if stuck:
                    self.waiting("the signing task has not started. Is the maintainer signed in on the "
                                 "signing PC?", words)
            else:
                queued_since = None
            if self.w.now() - started > WAIT_LIMIT:
                raise StillWaiting("the signing PC did not finish within two hours. Run this again to go on")
            self.w.sleep(POLL)
            if stuck:
                # Starting the task again does nothing while it runs.
                self.call(["start"] + words, timeout=120)
            status = self.read_status(words, started)

    def read_status(self, words: list, started: float) -> dict:
        """One status answer. The signing PC's answer is sometimes cut off
        while the signing task writes the file, so one that is not a JSON
        object is read again after the usual wait, a few times in a row and
        never past the wait's own limit."""
        bad = 0
        while True:
            out = self.call(["status"] + words, timeout=120)
            try:
                status = json.loads(out.decode("utf-8-sig"))
            except ValueError:  # JSONDecodeError and UnicodeDecodeError
                status = None
            if isinstance(status, dict):
                return status
            bad += 1
            # Asking again after the limit could end in a failure, not a wait.
            if self.w.now() + POLL - started > WAIT_LIMIT:
                raise StillWaiting("the signing PC did not finish within two hours. Run this again to go on")
            if bad >= STATUS_BAD_READS:
                raise Stop("the signing PC's status could not be read, %d times in a row" % bad)
            if bad == 1:
                self.w.say("the signing PC's status could not be read, trying again")
            self.w.sleep(POLL)

    def waiting(self, why: str, words: list) -> None:
        if not self.waiting_said:
            line = "WAITING %s (job %s phase %s)" % (why, words[0], words[1])
            self.w.say(line)
            self.tell(line)
            self.waiting_said = True

    def tell(self, line: str) -> None:
        """The line to the notify command, when there is one."""
        if self.notify_command:
            self.w.notify(self.notify_command, "PaperPull Windows signing %s: %s" % (self.version, line))

    # releases ------------------------------------------------------------------

    def drafts(self, name: str) -> list:
        listed = json_pages(self.w.gh("api", "--paginate", "repos/%s/releases?per_page=100" % REPO))
        return [r for r in listed if r.get("tag_name") == name]

    def put_draft(self, name: str, commit: str, data: bytes) -> None:
        for r in self.drafts(name):
            if not r.get("draft"):
                raise Stop("%s is a published release, and is never touched" % name)
            self.w.gh("api", "-X", "DELETE", "repos/%s/releases/%d" % (REPO, r["id"]))
        path = self.dir / "signed.zip"
        path.write_bytes(data)
        title = ("Signing rehearsal %s, not a release" if self.rehearsal
                 else "Windows signing handoff %s, not a release") % self.version
        self.w.gh("release", "create", name, "-R", REPO, "--draft", "--target", commit, "--title", title,
                  "--notes", "Signed files for one package run. Deleted once it has run. Never published.",
                  str(path))

    def drop_draft(self, name: str) -> None:
        for r in self.drafts(name):
            if not r.get("draft"):
                raise Stop("%s is a published release, and is never touched" % name)
            self.w.gh("api", "-X", "DELETE", "repos/%s/releases/%d" % (REPO, r["id"]))

    def package_run(self, state: dict, name: str, commit: str, jid: str, run: int, files: list) -> dict:
        """The package run that built from the signed files, waited for.
        Its number is saved as soon as it starts, so a command run again
        waits for the same one."""
        retried = False
        while True:
            if not state.get("package_run"):
                data = deterministic_zip({rel.replace("\\", "/"): (self.dir / "phase1" / rel.replace("\\", "/")).read_bytes()
                                          for rel in files})
                self.put_draft(name, commit, data)
                state["package_run"] = self.dispatch("package", jid, "stage_run=%d" % run,
                                                     "signed_release=" + name, "signed_sha256=" + sha256(data))
                state["signed_zip_sha256"] = sha256(data)
                self.save(state)
                self.w.say("started package run %d" % state["package_run"])
            package_run = int(state["package_run"])
            ended = self.wait_run(package_run, "package", any_end=True)
            if ended.get("conclusion") == "success":
                return ended
            # A runner that failed or was cancelled leaves nothing to
            # take. With --retry, once, a new package run is started from
            # the same checked stage and signed files, under its own run
            # number, so its phase 2 is a job of its own.
            why = "package run %d ended %s, https://github.com/%s/actions/runs/%d" % (
                package_run, ended.get("conclusion"), REPO, package_run)
            if not self.retry or retried:
                raise Stop(why + (". Run this again with --retry to start a new package run from the same "
                                  "stage and signed files" if not self.retry else ""))
            retried = True
            self.w.say(why + ". Starting a new one from the same stage and signed files")
            for key in ("package_run", "signed_zip_sha256", "package_workflow_commit"):
                state.pop(key, None)
            self.save(state)

    # the whole job -------------------------------------------------------------

    def run(self) -> Path:
        commit = self.resolve()
        state = self.load()
        if state and (state.get("commit") != commit or state.get("ref") != self.ref
                      or state.get("workflow_ref", self.workflow_ref) != self.workflow_ref):
            raise Stop("%s holds a job for %s at %s, and %s is now %s. Move it aside to start again"
                       % (shown(self.dir, self.root), state.get("ref"), state.get("commit"), self.ref, commit))
        if not state:
            state = {"version": self.version, "ref": self.ref, "commit": commit, "rehearsal": self.rehearsal,
                     "workflow_ref": self.workflow_ref}
            self.save(state)
        self.w.say("%s %s at %s" % ("rehearsal of" if self.rehearsal else "signing", self.ref, commit))
        agent = self.check_agent()
        files = fixed_files((AGENT_SOURCE / "files.txt").read_text(encoding="ascii"))

        run = self.stage_run(state, commit)
        unsigned_dir = self.dir / "unsigned"
        if not (unsigned_dir / "manifest.json").is_file():
            shutil.rmtree(unsigned_dir, ignore_errors=True)
            self.w.gh("run", "download", str(run), "-R", REPO, "-n", "PaperPull-to-sign", "-D", str(unsigned_dir))
        manifest = read_json(unsigned_dir / "manifest.json")
        want = check_manifest(manifest, files, version=self.version, commit=commit, run=run, ref=self.build_ref)
        check_unsigned(unsigned_dir / "files", want)
        unsigned = {rel: (unsigned_dir / "files" / rel.replace("\\", "/")).read_bytes() for rel in files}
        jid = job_id(self.version, run, commit, self.mode)
        job1 = {"kind": "paperpull-signing-job", "job_id": jid, "mode": self.mode, "version": self.version,
                "commit": commit,
                "run_id": run, "phase": 1, "files": [{"path": rel, "sha256": want[rel]} for rel in files]}
        why = check_job(job1, files)
        if why:
            raise Stop(why)
        found1 = self.sign_phase(state, "phase1", job1, unsigned)
        signed_hashes = {rel: found1[rel]["signed_sha256"] for rel in files}

        name = draft_name(self.version, run, self.rehearsal)
        package_dir = self.dir / "package"
        if not state.get("package_checked"):
            ended = self.package_run(state, name, commit, jid, run, files)
            state["package_workflow_commit"] = ended.get("head_sha")
            shutil.rmtree(package_dir, ignore_errors=True)
            self.w.gh("run", "download", str(state["package_run"]), "-R", REPO, "-n",
                      "PaperPull-signed-stage-package", "-D", str(package_dir))
            check_package(package_dir, self.version, signed_hashes)
            state["package_checked"] = True
            self.save(state)
        sums = check_package(package_dir, self.version, signed_hashes)
        self.drop_draft(name)

        names = windows_files(self.version)
        setup = (package_dir / names["setup"]).read_bytes()
        job2 = dict(job1, phase=2, package_run=int(state["package_run"]),
                    files=[{"path": names["setup"], "sha256": sums[names["setup"]]}])
        why = check_job(job2, files)
        if why:
            raise Stop(why)
        found2 = self.sign_phase(state, "phase2", job2, {names["setup"]: setup})

        final = self.dir / "final"
        shutil.rmtree(final, ignore_errors=True)
        final.mkdir(parents=True)
        shutil.copyfile(self.dir / "phase2" / names["setup"], final / names["setup"])
        for kind in ("zip", "msix"):
            shutil.copyfile(package_dir / names[kind], final / names[kind])
        shutil.copyfile(unsigned_dir / "manifest.json", final / "stage-manifest.json")
        digests = {n: sha256_file(final / n) for n in names.values()}
        (final / "SHA256SUMS.txt").write_text("".join("%s  %s\n" % (digests[n], n) for n in sorted(digests)),
                                              encoding="ascii")
        record = {
            "kind": "paperpull-windows-signing-record", "version": self.version, "ref": self.ref,
            "rehearsal": self.rehearsal, "commit": commit, "job_id": jid, "stage_run": run,
            "package_run": int(state["package_run"]), "workflow_ref": self.workflow_ref,
            "workflow_commits": {"stage": state.get("stage_workflow_commit"),
                                 "package": state.get("package_workflow_commit")},
            "signer": {k: self.pin[k] for k in ("thumbprint", "subject", "issuer")},
            "files": digests, "signed": found1, "installer": found2[names["setup"]], "agent": agent,
            "made": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.w.now())),
        }
        write_json(final / "record.json", record)
        check_record(final, self.version, commit, self.ref, self.rehearsal)
        self.w.say("done. %s" % shown(final, self.root))
        for n in sorted(digests):
            self.w.say("  %s  %s" % (digests[n], n))
        return final


# -- the agent -----------------------------------------------------------------------

def agent_files(commit: str) -> dict:
    """{name: bytes} of the agent at a commit, as a checkout writes them,
    so handoff.cmd has the CRLF line ends .gitattributes gives it."""
    out = {}
    for name in AGENT_FILES:
        p = subprocess.run(["git", "-C", str(HERE), "cat-file", "--filters",
                            "%s:packaging/windows_signing/%s" % (commit, name)], capture_output=True)
        if p.returncode != 0:
            raise Stop("packaging/windows_signing/%s is not in %s" % (name, commit))
        out[name] = p.stdout
    return out


def _scp(local: Path, remote: str) -> None:
    try:
        p = subprocess.run(["scp", "-q", "-o", "BatchMode=yes", "-r", str(local), "%s:%s" % (SSH_HOST, remote)],
                           capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise Stop("copying %s to the signing PC timed out after 300 s" % local.name)
    except OSError:
        raise Stop("scp could not be run")
    if p.returncode != 0:
        raise Stop("copying %s to the signing PC failed, exit %d" % (local.name, p.returncode))


def _remote(command: str, timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(["ssh", "-o", "BatchMode=yes", SSH_HOST, command], capture_output=True,
                          text=True, timeout=timeout)


_SSH_NAMES = []


def clean(text: str) -> str:
    """text with this checkout, this machine's home and any other home
    folder put as placeholders, so no local path is said or sent."""
    for path, holder in sorted(((str(HERE), "<checkout>"), (str(Path.home()), "~")), key=lambda p: -len(p[0])):
        if len(path) > 1:
            text = text.replace(path, holder).replace(path.replace("\\", "/"), holder)
    text = re.sub(r"(?<![\w~])/(?:home|Users|root)(?:/[^\s/'\":]+)?", "~", text)
    return re.sub(r"(?i)\b[a-z]:[\\/]+users[\\/]+[^\\/\r\n\"'<>|:]+", "%USERPROFILE%", text)


def ssh_names() -> dict:
    """The signing PC's account, host name and address as ssh resolves
    SSH_HOST, only to keep them out of what is said. Read once."""
    if not _SSH_NAMES:
        names = {"alias": SSH_HOST}
        try:
            p = subprocess.run(["ssh", "-G", SSH_HOST], capture_output=True, text=True, timeout=30)
            for line in p.stdout.splitlines():
                key, _, value = line.partition(" ")
                if key in ("user", "hostname") and value.strip():
                    names[key] = value.strip()
                elif key == "identityfile" and value.strip():
                    names.setdefault("identities", []).append(os.path.expanduser(value.strip()))
        except (OSError, subprocess.TimeoutExpired):
            pass
        _SSH_NAMES.append(names)
    return _SSH_NAMES[0]


def ssh_redact(text: str, names: dict) -> str:
    """ssh's own words with the account, the host and any address in them
    as placeholders, so a failed connection can be said and sent to the
    notifier."""
    pairs = sorted(((names.get(k) or "", holder) for k, holder in
                    (("hostname", "<host>"), ("alias", "<host>"), ("user", "<account>"))),
                   key=lambda p: -len(p[0]))
    for identity in sorted(names.get("identities") or [], key=len, reverse=True):
        if len(identity) > 3:
            text = text.replace(identity, "<identity file>")
    text = re.sub(r"(?i)(identity file|key file|load key) \"?(?:[a-z]:)?[^\s\":<]+\"?", r"\1 <identity file>", text)
    text = clean(text)
    for value, holder in pairs:
        if len(value) > 1:
            text = re.sub(r"(?<![\w.-])%s(?![\w-])" % re.escape(value), holder, text, flags=re.I)
    text = re.sub(r"[^\s@'\"]+@(?=[^\s@'\"]+)", "<account>@", text)
    text = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<address>", text)
    # An IPv6 address, never a time of day, which has two colons only.
    text = re.sub(r"(?i)(?<![\w:])[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}(?![\w:])",
                  lambda m: "<address>" if m.group().count(":") >= 4 or "::" in m.group() else m.group(), text)
    return re.sub(r"(?i)\b[\w-]+(?:\.[\w-]+)*\.(?:ts\.net|local|lan|home|internal)\b", "<host>", text)


def redact(text: str, private: dict) -> str:
    """text with the signing PC's own folders and names, as private gives
    them ({"USERPROFILE": "C:\\Users\\me", ...}), and this machine's home
    put as placeholders. Any other Windows profile path is put as one too."""
    pairs = []
    for key in ("LOCALAPPDATA", "USERPROFILE"):
        value = (private.get(key) or "").strip()
        if len(value) > 3:
            pairs += [(value, "%" + key + "%"), (value.replace("\\", "/"), "%" + key + "%")]
    home = str(Path.home())
    if len(home) > 1:
        pairs.append((home, "~"))
    for key, holder in (("COMPUTERNAME", "<computer>"), ("USERDOMAIN", "<computer>"), ("USERNAME", "<account>")):
        value = (private.get(key) or "").strip()
        if len(value) > 1 and "%" not in value:
            pairs.append((value, holder))
    # Longest first, so a computer name holding the account's is put whole.
    for value, holder in sorted(pairs, key=lambda p: -len(p[0])):
        text = re.sub(re.escape(value), lambda _: holder, text, flags=re.I)
    # Up to the next separator, so a profile named with a space is put whole.
    text = re.sub(r"(?i)\b[a-z]:[\\/]+users[\\/]+[^\\/\r\n\"'<>|:]+", "%USERPROFILE%", text)
    return ssh_redact(text, ssh_names())


def _private() -> dict:
    """The signing PC's folders and names, only to keep them out of what is
    printed. Empty when it does not say."""
    keys = ("USERPROFILE", "LOCALAPPDATA", "USERNAME", "COMPUTERNAME", "USERDOMAIN")
    try:
        said = _remote("echo " + ";".join("%" + k + "%" for k in keys), timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return {}
    values = said.split(";")
    return dict(zip(keys, values)) if len(values) == len(keys) else {}


def _show(done: subprocess.CompletedProcess, private: dict) -> None:
    """What a script on the signing PC said, with what names the PC or its
    account put as placeholders, or only its exit code when the PC's names
    could not be read."""
    if not private:
        print("the signing PC's script exited %d. Its own words are not shown, since its names could not be "
              "read to keep them out" % done.returncode)
        return
    print(redact((done.stdout + done.stderr).strip(), private))


def install_agent(commit: str) -> int:
    """Copies packaging/windows_signing at a commit to the signing PC and
    has install.ps1 check and install it."""
    import tempfile
    files = agent_files(commit)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "agent-incoming"
        src.mkdir()
        for name, data in files.items():
            (src / name).write_bytes(data)
        hashes = Path(tmp) / "agent-incoming.sha256"
        hashes.write_text("".join("%s  %s\n" % (sha256(files[n]), n) for n in AGENT_FILES), encoding="ascii")
        _remote(r'if exist "%LOCALAPPDATA%\PaperPull-Signing\agent-incoming" rmdir /s /q '
                r'"%LOCALAPPDATA%\PaperPull-Signing\agent-incoming"')
        _scp(src, "AppData/Local/PaperPull-Signing/")
        _scp(hashes, "AppData/Local/PaperPull-Signing/")
        # install.ps1 checks every other file. It is checked here before it runs.
        said = _remote(r'powershell -NoProfile -Command "(Get-FileHash -Algorithm SHA256 -LiteralPath '
                       r'$env:LOCALAPPDATA\PaperPull-Signing\agent-incoming\install.ps1).Hash"')
        if said.stdout.strip().lower() != sha256(files["install.ps1"]):
            print("install.ps1 on the signing PC is not the one sent", file=sys.stderr)
            return 1
        done = _remote(r'powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File '
                       r'"%LOCALAPPDATA%\PaperPull-Signing\agent-incoming\install.ps1" '
                       r'-Source "%LOCALAPPDATA%\PaperPull-Signing\agent-incoming" '
                       r'-Hashes "%LOCALAPPDATA%\PaperPull-Signing\agent-incoming.sha256"')
        _show(done, _private())
        if done.returncode == 0:
            try:
                has = json.loads(World().ssh(["version"], timeout=120)[1].decode("utf-8-sig")).get("signtool")
            except (ConnectionError, ValueError, AttributeError):
                has = None
            print("signtool: found" if has else
                  "signtool: not found. Install the Windows SDK's signing tools (Windows Kits 10), which put "
                  "signtool.exe under %ProgramFiles(x86)%\\Windows Kits\\10\\bin\\<version>\\x64")
        _remote(r'rmdir /s /q "%LOCALAPPDATA%\PaperPull-Signing\agent-incoming" & '
                r'del "%LOCALAPPDATA%\PaperPull-Signing\agent-incoming.sha256"')
        return done.returncode


def test_agent() -> int:
    """Runs the installed agent's job check on the signing PC against
    packaging/windows_signing/tests/job_cases.json, and its signing loop
    and log with signtool replaced (tests/test_sign_loop.ps1)."""
    tests = AGENT_SOURCE / "tests"
    _remote(r'if not exist "%LOCALAPPDATA%\PaperPull-Signing\agent-tests" mkdir '
            r'"%LOCALAPPDATA%\PaperPull-Signing\agent-tests"')
    for name in ("test_validation.ps1", "test_sign_loop.ps1", "job_cases.json"):
        _scp(tests / name, "AppData/Local/PaperPull-Signing/agent-tests/")
    code, private = 0, _private()
    for script in ("test_validation.ps1", "test_sign_loop.ps1"):
        done = _remote(r'powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File '
                       '"%LOCALAPPDATA%\\PaperPull-Signing\\agent-tests\\' + script + '"')
        _show(done, private)
        code = code or done.returncode
    return code


# -- the command ---------------------------------------------------------------------

def job_file_words(e: OSError, signing, version: str) -> str:
    """What a failed read or write of a job's own file says. Its name only
    when it is one of the job's own files in the job's own folder, and
    anything else by its kind alone, so no other path is ever said."""
    unexpected = "an unexpected %s" % type(e).__name__
    if signing is None or not e.filename or not isinstance(e.filename, str):
        return unexpected
    path = Path(os.path.abspath(e.filename))
    if Path(os.path.abspath(signing.dir)) not in path.parents:
        return unexpected
    name = path.name
    try:
        signed = {f.replace("\\", "/").rsplit("/", 1)[-1]
                  for f in fixed_files((AGENT_SOURCE / "files.txt").read_text(encoding="ascii"))}
    except OSError:
        signed = set()
    known = signed | {"state.json", "manifest.json", "stage-manifest.json", "record.json", "signed.zip",
                      "SHA256SUMS.txt", "notes-after.md"}
    # A save's own file, state.json.<random>.tmp, is the file it saves, and
    # is said by that name, never its own, which could be any.
    saving = re.fullmatch(r"(.+?\.(?:json|txt|md|zip))(?:\.[^.]+)?\.tmp", name)
    own = saving.group(1) if saving else name
    if own not in known and not re.fullmatch(r"PaperPull-%s(-setup\.exe|\.zip|\.msix)" % re.escape(version), own):
        return unexpected
    folder = ".release/windows-signing/%s" % signing.dir.name
    if saving:
        return "%s could not be saved, %s. Check that %s can be written, then run this again" % (
            own, type(e).__name__, folder)
    if isinstance(e, FileNotFoundError):
        return ("%s, kept from an earlier run of this job, is missing. Move %s aside to start over"
                % (name, folder))
    return ("%s in this job's folder could not be read or written, %s. Check %s, then run this again"
            % (name, type(e).__name__, folder))


def main(argv=None) -> int:
    # Ctrl-C, from any command, in fixed words and never a traceback, whose
    # paths name the maintainer's folders.
    try:
        return _main(argv)
    except KeyboardInterrupt:
        print("stopped by Ctrl-C", file=sys.stderr)
        return 130


def _main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("sign", help="sign a version's Windows package on the signing PC")
    s.add_argument("version")
    s.add_argument("--ref", help="a branch to rehearse on, never released (the tag v<version> otherwise)")
    s.add_argument("--rehearsal", action="store_true", help="a rehearsal on the tag itself, never released")
    s.add_argument("--workflow-ref", default="main",
                   help="the branch whose Windows package workflow runs the build (main)")
    s.add_argument("--notify-command", default=os.environ.get("PAPERPULL_SIGN_NOTIFY", ""),
                   help="a command run, once with a one-line message as its last argument, when the job "
                        "starts waiting for SimplySign and when it stops (PAPERPULL_SIGN_NOTIFY)")
    s.add_argument("--retry", action="store_true",
                   help="try a job again that failed in signtool or in the agent, never one with a wrong file, "
                        "and start a new package run when the saved one failed or was cancelled")
    i = sub.add_parser("install-agent", help="install packaging/windows_signing on the signing PC")
    i.add_argument("--commit", default="HEAD")
    sub.add_parser("test-agent", help="run the agent's job check against the shared cases on the signing PC")
    c = sub.add_parser("check-record", help="check a signing record for tools/release.sh")
    c.add_argument("version")
    c.add_argument("commit")
    c.add_argument("folder")
    args = ap.parse_args(argv)

    if args.command == "check-record":
        try:
            check_record(Path(args.folder), args.version, args.commit)
        except Stop as e:
            print(str(e), file=sys.stderr)
            return 1
        except Exception as e:
            print("the signing record could not be checked, %s" % type(e).__name__, file=sys.stderr)
            return 1
        return 0
    if args.command in ("install-agent", "test-agent"):
        try:
            return install_agent(args.commit) if args.command == "install-agent" else test_agent()
        except Stop as e:
            print(str(e), file=sys.stderr)
            return 1
        except subprocess.TimeoutExpired:
            print("the signing PC did not answer in time", file=sys.stderr)
            return 1
        except Exception as e:
            print("stopped, an unexpected %s" % type(e).__name__, file=sys.stderr)
            return 1

    if not re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", args.version):
        print("the version is N.N.N, as in VERSION", file=sys.stderr)
        return 2
    ref = args.ref or "v" + args.version
    if args.ref and TAG_LIKE.match(args.ref):
        print("--ref is for a rehearsal on a branch. A release signs its own tag, with no --ref,"
              " and --rehearsal rehearses on it", file=sys.stderr)
        return 2
    signing = None
    try:
        signing = Signing(World(), args.version, ref, workflow_ref=args.workflow_ref, rehearsal=args.rehearsal)
        signing.retry = args.retry
        signing.notify_command = args.notify_command
        signing.run()
    except StillWaiting as e:
        print("still waiting, %s" % e, file=sys.stderr)
        signing.tell("still waiting, %s" % e)
        return 3
    except Stop as e:
        print("stopped, %s" % e, file=sys.stderr)
        if signing is not None:
            signing.tell("stopped, %s" % e)
        return 1
    except Exception as e:
        # Never a traceback, whose paths name the maintainer's folders.
        if isinstance(e, OSError):
            why = job_file_words(e, signing, args.version)
        else:
            why = "an unexpected %s" % type(e).__name__
        print("stopped, %s" % why, file=sys.stderr)
        if signing is not None:
            signing.tell("stopped, %s" % why)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
