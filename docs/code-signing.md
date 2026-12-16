# Code signing

## Status

**macOS is signed and notarized.** The `.dmg` and the app inside it are
signed with the maintainer's Developer ID, notarized by Apple, and stapled,
so they open on any Mac with no warning. There is one for Apple Silicon
and one for Intel.

**Windows is signed with TNE Enterprises LLC's Certum certificate.** The
installer, and the `PaperPull.exe` and the bundled Python's own programs and
libraries inside the installer, the portable zip and the MSIX, are signed
with the code signing certificate Certum issued to TNE Enterprises LLC, the
company behind PaperPull, and timestamped by Certum, so Windows names the
publisher instead of calling it unknown. The certificate's key lives in
Certum's SimplySign cloud and only the maintainer's signing PC can use it,
so the signing happens there, between two runs of the build workflow, as
[below](#how-a-release-is-built). Releases 0.70 to 0.73 were signed with an
Azure Artifact Signing certificate in the maintainer's name instead. That
service is no longer available to the project, and the workflow's Azure
steps stay only as code that runs when the repository is set up for it. SmartScreen builds its trust in a publisher from downloads
over time, so a new certificate can still meet its prompt for a while, and
that fades as the signed releases are used. The timestamp keeps a signature
valid after its certificate has expired.

**The Microsoft Store edition is signed by the Store.** The same build
produces an unsigned `.msix`, and the Store signs it with Microsoft's
certificate on submission, so a Store install shows no warning. That
edition costs $9.99, one time, and is otherwise the same program.

## How a release is built

Nothing that ships is built on a developer's machine.

1. A maintainer pushes a version tag (`v0.19.0`, say) to this repository.
2. The [Windows package](../.github/workflows/build-windows.yml) workflow
   runs on a clean GitHub-hosted Windows runner. It checks out that exact
   commit, downloads CPython from python-build-standalone and checks it
   against the SHA-256 its publisher lists, installs the project's
   dependencies from PyPI with pip checking every file against the hash in
   the lock, stages only the files git tracks, refuses to continue if any
   config, download history, browser profile or PDF is found in the stage,
   runs a smoke test under the packaged interpreter that also asks it which
   Python it is, and compiles the installer with Inno Setup.
3. Between staging and packaging, `PaperPull.exe` and the bundled Python's
   own programs and libraries are signed, then the zip, the MSIX and the
   installer are built from the signed stage, and the installer is signed.
   With the Certum certificate this is
   [`tools/windows_sign.py`](../tools/windows_sign.py), run by the
   maintainer, as [Signing on the signing PC](#signing-on-the-signing-pc)
   describes. A stage run of the workflow uploads the tested stage
   unsigned, with the SHA-256 of every file in it. The 30 files to sign go
   to the signing PC and come back signed, and are checked, before a package
   run builds the zip, the MSIX and the installer from them without
   building anything again, and checks each one again. The installer goes
   back to the signing PC. Every file that comes back has to be exactly the
   file that was sent but for its signature, signed by the pinned
   certificate, and timestamped, or the job stops. If any file comes out
   unsigned, or any program or library of the bundled Python is left
   without a valid signature, nothing is released.
4. The signed installer, the portable zip, the MSIX and a `SHA256SUMS.txt`
   taken after signing are kept, with a record of the commit, the runs, and
   every file's signature, on the maintainer's machine.
5. The [macOS package](../.github/workflows/build-macos.yml) workflow runs
   on the same tag, twice side by side, on a clean GitHub-hosted Apple
   Silicon runner for the arm64 dmg and an Intel one for the x86_64 dmg.
   Each builds the bundle from the same commit, signs every binary in it
   with the Developer ID certificate held in the repository's secrets,
   sends the bundle to Apple for notarization, staples the ticket, then does the same
   for the disk image. The certificate lives in a keychain that exists only
   for that job and is deleted when it ends. The Python inside the bundle
   is checked against the SHA-256 its publisher lists before it is used,
   and its packages against the hashes in the Mac lock.
6. A maintainer runs `tools/release.sh`, which waits for a passing Tests
   run of the tag's own commit, takes the Windows files from the signing
   record, which must be for that commit, and publishes nothing when there
   is none (never falling back to the tag's Windows package run, which is
   unsigned), takes only package runs built from that commit, checks each file
   against the checksums published with it, and makes the GitHub release
   only when every download is there. No step
   in the workflow publishes on its own. Every action a workflow runs is
   named by its full commit, so nobody can change one by moving its tag.

Anyone can rebuild the package themselves with
`python packaging/build_windows.py --installer` and compare checksums.

## What is inside the package, and who wrote it

Everything in the installer is either this project's own source, CPython
as python-build-standalone builds it from the Python Software Foundation's
source, or an open-source Python package installed from PyPI at build time.
The packages are pinned in `packaging/requirements.in`, and
`packaging/lock.py` writes the lock for each system and architecture,
`packaging/requirements-windows-x64.txt` and the rest, with the hash of
every file. There is no proprietary code and nothing that is not also in
this repository, on PyPI or in python-build-standalone's releases.

This project's certificate signs its own programs, the installer and
`PaperPull.exe`, and the bundled Python's own programs and libraries,
`python.exe`, `pythonw.exe`, `python312.dll`, `python3.dll` and the files
in `python\DLLs`. python-build-standalone does not sign those, where the
builds from python.org came signed by the Python Software Foundation, and
Windows features such as Smart App Control trust a signed file more
readily. The archive they come in is checked against its pinned SHA-256,
the build records the SHA-256 of each of these files as the archive held
it, and the workflow signs them only while every one still matches its
record, so the signature goes on exactly the files python-build-standalone
published. Everything else keeps whatever
signature its publisher gave it. The Visual C++ runtime DLLs keep
Microsoft's, and the packages installed from PyPI, with their small
launchers in `python\Scripts`, carry their own or none.

## Privacy

The policy is [PRIVACY.md](../PRIVACY.md). In one sentence, this program does
not transfer any information to other networked systems unless specifically
requested by the user.

Concretely, the only sites it contacts are the providers a user signs in to
themselves, and only when the user starts a run. It does not phone home or
send telemetry. It asks GitHub whether a newer version exists only when the
user has turned that check on in Settings and then presses the button for
it, and never at launch or in the background. On a Mac, and on Windows when
it was installed with the installer, it downloads a newer version from
GitHub only when the user then presses the button for that, and on Windows
it runs the new installer only if it carries the publisher's signature
described above. The one other download it may
offer is a browser, at sign-in time, only if no usable browser is already on
the machine, and only after the user agrees on screen. Everything it saves stays
on the user's own computer.

## Team

PaperPull is maintained by one person. Contributed providers arrive as pull
requests and are reviewed before they merge. Branch protection on `main`
requires a pull request.

| Role | Who | What it means |
|------|-----|---------------|
| Authors | [rheeloaded](https://github.com/rheeloaded) | May change source code without a separate review |
| Reviewers | [rheeloaded](https://github.com/rheeloaded) | Review every change from anyone who is not an Author before it merges |
| Approvers | [rheeloaded](https://github.com/rheeloaded) | Push the version tags whose builds are signed, and hold the SimplySign account that signs them |

Contributors whose providers are in the repository, David Rudnick, David
Riordan and Champ, hold none of these roles. Their work is reviewed and
merged by the maintainer.

All roles use multi-factor authentication for GitHub and SimplySign.

## Moving to the Certum certificate, once, by hand

A copy of PaperPull checks that an update is signed by the publisher
before it runs it, and that the copy itself is, by the rules of its own
release. Every copy from before the first release that accepts the Certum
certificate knows only the Azure certificate. Such a copy turns down a
release signed by Certum, saying the installer is not signed by
PaperPull's publisher. That is the check working, not a fault, and there
is no release in between that carries both, since Azure Artifact Signing
is no longer available to sign one.

So a copy installed with `setup.exe` before 0.78.0 installs 0.78.0, the
first release that accepts Certum, by hand, once. Download
`PaperPull-0.78.0-setup.exe` from its release page and run it. It installs
over the old copy and keeps its settings, and from then on the panel's
update check can install later versions again. The Windows files added
later to 0.74.0 to 0.77.0 are signed by Certum too, but their own update
check is the old one, so a copy of one of them is moved by hand the same
way. Copies of the unsigned `windows-test` builds, and copies built
locally, never update themselves, and are moved the same way.

The zip has no updater. It is updated by hand, as before, and nobody is
asked to delete or replace their folder.

The Microsoft Store edition is not affected. The Store signs and updates
it, so a Store copy updates through the Store. It should not be moved to
the installer, which would install a second copy beside it and leave the
Store's in place.

The maintainer's own certificate is accepted from Microsoft's Artifact
Signing only, and TNE Enterprises LLC's from Microsoft's or exactly
Certum's 2021 code signing intermediate (`gui/updater.py`).

## Signing on the signing PC

The maintainer's signing PC is a Windows PC signed in to SimplySign
Desktop, which the Linux machine that drives a release reaches over SSH
with a key of its own. Nothing on the PC builds or packages anything.
It needs signtool, from the Windows SDK's signing tools, which put it
under `%ProgramFiles(x86)%\Windows Kits\10\bin\<version>\x64`. The agent
takes the newest there, unless `%LOCALAPPDATA%\PaperPull-Signing\sdk`
holds a copy of its own, and `install-agent` says whether it found one.

**Once, and after any change to `packaging/windows_signing`:**

    python tools/windows_sign.py install-agent
    python tools/windows_sign.py test-agent

`install-agent` copies the agent from the checkout's commit to the PC, with
the SHA-256 of every file as that commit holds it, and the agent's
`install.ps1` refuses anything else. It installs to
`%LOCALAPPDATA%\PaperPull-Signing\agent`, and registers the scheduled task
"PaperPull Signing", which runs only while the maintainer is signed in and
in that session, so a SimplySign prompt shows where the maintainer can
answer it. `test-agent` runs the agent's own check of a job over the cases
in `packaging/windows_signing/tests/job_cases.json`, which
`core/tests/test_windows_signing.py` holds the orchestrator to as well.
Before every job the orchestrator checks the agent on the PC is the one in
its checkout.

**For a release,** after the tag is pushed:

    python tools/windows_sign.py sign 0.78.0
    bash tools/release.sh 0.78.0

`sign` finds the tag's stage run, or starts one, and checks that it built
the tag's commit. Only files from the list in
`packaging/windows_signing/files.txt` are signed, each only while its
SHA-256 is the one the stage run recorded, with the certificate pinned in
`packaging/windows_signing/signer.json` by its thumbprint, its subject and
its issuer. Only a stage run started by hand in this repository, by the
account `gh` is signed in as, on the workflow branch from a commit that
branch holds, is taken, never one a pull request or a fork started. A
run that was rerun is taken only when the same account both started it
and reran it. A newer one that is not is passed over for the next, or a
new stage when there is none. A stage run of the ref that built another commit, as when
a branch moved, or whose files GitHub has since expired, is set aside
for a new one. Every signature that comes back is checked on
the Linux machine from its bytes (`tools/authenticode.py`): the program is
the one sent, the signer the pinned certificate, and the timestamp by an
authority whose chain reaches Certum Trusted Network CA 2, pinned in
`signer.json` by its key. The package run checks the same of each signed
file against its own stage before building from it. The signed files reach the package run through a draft release
named `windows-signing-<version>-<run>`, which is never published and is
deleted once the package run has its files. Reading a draft takes the
right to write releases, so a job of its own, which checks out and runs
no code, takes the file and hands it on. The job that builds runs with
read rights only, and no checkout leaves a credential behind. The result is in
`.release/windows-signing/<version>/final`, with `record.json` naming the
commit, both runs, and the SHA-256, signer and timestamp of every file.

When SimplySign needs the maintainer, signed out or asking for its code,
the job waits for up to two hours and says so in one line starting
`WAITING`. Sign in to SimplySign Desktop on the PC, through RustDesk from
elsewhere, and the job goes on by itself. It exits with code 3 if the wait
runs out, and running the same command again carries on. A signature by
any other certificate, a file that is not the one that was sent, or one
without a timestamp stops the job with code 1, and it is not retried.
Running `sign` again for the same version always carries on with the same
commit and the same stage run, and never signs a file twice that came back
signed and checked. If the package run failed or was cancelled, `sign`
says so, and `sign --retry` starts one new package run from the same
checked stage and signed files. A stage whose files GitHub has expired
before the package run built from them cannot be used again, and `sign`
says to start over. Once that package run succeeded, its package is all
that is needed, and `sign` carries on from it while GitHub keeps it. To start over, move
`.release/windows-signing/<version>` aside.

To hear of a wait away from the screen, give a notifier:

    python tools/windows_sign.py sign 0.78.0 --notify-command "notify-send PaperPull"

or set `PAPERPULL_SIGN_NOTIFY` to the same. It runs once when the job
starts waiting for SimplySign, and once when it stops with code 1 or 3,
with a one-line message added as its last argument. The command is split
into words as this system's shell would split them (on Windows, double
quotes group and backslashes stay), or given as a JSON list of words, and
run with no shell, so nothing in the message is ever run. On Windows only
whole words may be quoted. A command with a quoted value inside a word,
such as `--title="two words"`, must be given as a JSON list,
`["notify.exe", "--title=two words"]`. A notifier that fails is said and otherwise
ignored.

The signing PC's `sign.log` and each job's `status.json` hold fixed words
only: codes, job ids and the names on the list of files. The timestamp's
signer is held to the pin and written as `certum_timestamp`, never as its
certificate's own subject. `install-agent` and `test-agent` print what the
PC's scripts say with its folders, account and computer names put as
placeholders, or only their exit code. signtool's own
output, which names full paths, is read into a code and deleted, and a run
that was stopped has what it left swept away when the task next starts.

A suffixed prerelease, such as `0.31.0-kroger.1`, is not signed. Its
release ships the Mac and Server files only, and `tools/release.sh` says
so. Signing takes plain N.N.N versions alone, as the signing PC's job
check, the run names and the updater's installer name do, and widening
all of them for a prerelease was the larger change.

A rehearsal runs the same way on a branch, `sign <version> --ref <branch>`,
or on a release's own tag with `--rehearsal`. Any run whose workflow is
not main's, `--workflow-ref <branch>`, is a rehearsal too, since that
branch's packaging steps were never reviewed onto main. Its draft release is named
`signing-rehearsal-...`, its record is marked as a rehearsal, and
`tools/release.sh` never takes it. Its jobs on the signing PC are named
`rehearsal-...` and a release's `release-...`, so a release of a tag that
was rehearsed starts its own jobs.

Without a record for the tag's commit, `tools/release.sh` publishes
nothing and says to sign first. It never falls back to the Windows
package run of the tag, which is unsigned now. The record must hold the
signer, timestamp and SHA-256 of each of the 30 files and of the
installer, by the pinned certificate, and come from main's workflow. The
zip must hold exactly the files the stage run staged, as its manifest
kept beside the record (`stage-manifest.json`) lists them by SHA-256, each
the stage's own but for the signed ones, which must be as the record
says, each signed as pinned and timestamped when read from the zip, and
the version's own `VERSION`. The installer's own signature is checked again from its bytes
before it is taken, and its signed version resource must name the
version, so the Python that runs `tools/release.sh` needs `cryptography`,
and without it nothing is published. A suffixed version is
refused unless `--prerelease` is given, since without it the release
would go out as a stable one with no Windows files.

The Windows files of 0.74.0 to 0.77.0, which went out without them, are
added to their published releases from the same record with
`python tools/release_windows.py plan <version>`, which changes nothing,
then `attach <version>`. It adds only the installer and the zip, checks
that nothing else on the release changed, and updates the notes only if
they are still the ones `plan` read. GitHub's release edit cannot be
made conditional on the notes it replaces, so an edit someone saves in
the moment between that last read and the edit is still lost.

The SSH key the orchestrator uses can be pinned to the agent alone, so it
can run nothing else on the PC. In
`C:\ProgramData\ssh\administrators_authorized_keys`, put this before the
key, on its line:

    command="%LOCALAPPDATA%\PaperPull-Signing\agent\handoff.cmd",no-port-forwarding,no-pty

`install-agent` and `test-agent` copy files with scp and need the key
unpinned, or a second key for maintenance. This has not been tried yet.

**What the signing PC trusts.** The agent signs whatever an SSH caller
sends it under one of the 30 names on the list, or as the installer, once
the bytes match the SHA-256 in the same submission. It has no evidence of
its own that a stage or package run built them, so whoever holds the key
can have any program signed under an allowed name. The pinned forced
command above narrows what the key can run on the PC, and not what it can
have signed. This is an accepted risk. The Linux machine that holds the
key also holds the GitHub credentials that start the runs and publish the
release, so a signing PC that checked the runs itself would only move the
trust to the same machine. Keep the key on that machine alone, with a
passphrase or in an agent, and remove it from `administrators_authorized_keys`
if that machine is ever in doubt.

## Setting up Azure signing (no longer used)

Azure Artifact Signing is no longer available to the project. The
workflow's build job still signs with it when the repository variable
`ARTIFACT_SIGNING_ENDPOINT` is set, and builds unsigned when it is not, so
a fork builds without any of this. A tag push with the variable set and
the service gone fails that job, which publishes nothing either way. What
the setup was:

1. In Azure, the Artifact Signing account and a Public Trust certificate
   profile, with the identity validation they need.
2. In Microsoft Entra ID, an app registration for the workflow. On it, a
   federated credential of the GitHub Actions kind for this repository with
   the entity type Environment and the environment name `release`. No client
   secret.
3. On the Artifact Signing account, the role Artifact Signing Certificate
   Profile Signer for that app registration.
4. In the GitHub repository, an environment named `release`, holding the
   secrets `AZURE_CLIENT_ID` (the app registration's client id) and
   `AZURE_TENANT_ID`, and the repository
   variables `ARTIFACT_SIGNING_ENDPOINT` (the account's URI from its
   Overview page, such as `https://eus.codesigning.azure.net/`),
   `ARTIFACT_SIGNING_ACCOUNT` and `ARTIFACT_SIGNING_PROFILE`.
5. Run the Windows package workflow by hand once and check that its step
   named "Check every shipped program is signed" names the certificate.

## Reporting a problem

If a signed binary does not match what this repository builds or the
CPython archive it pins (the signature aside), or if you
believe a release was signed that should not have been, open an issue or
follow [SECURITY.md](../SECURITY.md).
