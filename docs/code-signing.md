# Code signing

## Status

**macOS is signed and notarized.** The `.dmg` and the app inside it are
signed with the maintainer's Developer ID, notarized by Apple, and stapled,
so they open on any Mac with no warning. There is one for Apple Silicon
and one for Intel.

**Windows is signed by SignPath Foundation.** Free code signing is
provided by [SignPath.io](https://about.signpath.io), with a certificate by
[SignPath Foundation](https://signpath.org). From the first release built
after the move, the installer and the `PaperPull.exe` inside the installer,
the portable zip and the MSIX are signed and timestamped, and Windows names
the publisher as SignPath Foundation. Releases up to 0.73.0 were signed with
the maintainer's Azure Artifact Signing certificate, which has been retired.
The bundled Python's own programs and libraries are not signed by this
project, see below. SmartScreen builds its trust in a publisher from
downloads over time, so a new certificate can still meet its prompt for a
while, and the timestamp keeps a signature valid after its certificate has
expired.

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
3. Between staging and packaging, the workflow sends `PaperPull.exe`, the
   one program this project compiles, to SignPath, then builds the zip, the
   MSIX and the installer around the signed copy, and sends the installer.
   Nothing else is sent. Each signing request names the release's version,
   and SignPath refuses a file whose name, product, company or version
   differs from what the project's artifact configuration requires. A
   maintainer approves each request in SignPath by hand. The request goes
   out from the repository's `release` environment with a token kept there,
   and SignPath checks that it came from a GitHub-hosted run of this
   repository.
4. Before anything is uploaded, the workflow checks that both files carry a
   valid signature, trusted by Windows itself, with exactly the expected
   subject and issuer and a timestamp, that the zip, the installed copy and
   the MSIX carry the signed `PaperPull.exe` byte for byte, that the bundled
   Python is still exactly what its checked archive held, and that
   PaperPull starts from the zip and from the installed copy. It also
   checks that the release's own update check accepts the signer. Any
   failure stops the job. Production signing is switched on by a variable
   in the `release` environment, and until it is, a tag's build stops at
   its first step, so no unsigned Windows package is ever built for a
   release.
5. The workflow uploads the signed installer, the portable zip, the MSIX and
   a `SHA256SUMS.txt` taken after signing, as run artifacts.
6. The [macOS package](../.github/workflows/build-macos.yml) workflow runs
   on the same tag, twice side by side, on a clean GitHub-hosted Apple
   Silicon runner for the arm64 dmg and an Intel one for the x86_64 dmg.
   Each builds the bundle from the same commit, signs every binary in it
   with the Developer ID certificate held in the repository's secrets,
   sends the bundle to Apple for notarization, staples the ticket, then does the same
   for the disk image. The certificate lives in a keychain that exists only
   for that job and is deleted when it ends. The Python inside the bundle
   is checked against the SHA-256 its publisher lists before it is used,
   and its packages against the hashes in the Mac lock.
7. A maintainer runs `tools/release.sh`, which waits for a passing Tests
   run of the tag's own commit, takes only package runs built from that
   commit by a tag push, checks each artifact against the checksums its run published,
   and makes the GitHub release only when every download is there. No step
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

Only this project's own programs are signed, the installer and
`PaperPull.exe`. SignPath Foundation signs only what a project builds from
its own source, so the bundled Python's own programs and libraries,
`python.exe`, `pythonw.exe`, `python312.dll`, `python3.dll`, the Visual C++
runtime DLLs and the files in `python\DLLs`, ship exactly as
python-build-standalone published them, unsigned, inside the signed
installer. The archive they come in is checked against its pinned SHA-256,
the build records the SHA-256 of each of these files as the archive held
it, and every copy that ships, in the zip, in the installed folder and in
the MSIX, is checked against that record before a release can be made. A
file that is missing, changed or not from the archive stops the build.
`packaging/signpath/upstream-files.txt` lists them. Everything else keeps
whatever signature its publisher gave it, and the packages installed from
PyPI, with their small launchers in `python\Scripts`, carry their own or
none. Releases up to 0.73.0 signed the Python files with the maintainer's
own certificate.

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
| Approvers | [rheeloaded](https://github.com/rheeloaded) | Push the version tags whose builds are signed, and approve each signing request in SignPath |

Contributors whose providers are in the repository, David Rudnick, David
Riordan and Champ, hold none of these roles. Their work is reviewed and
merged by the maintainer.

All roles use multi-factor authentication for GitHub and for SignPath.

## Setting up Windows signing (maintainer, once)

A fork builds nothing for a release without its own SignPath project, since
the release workflow stops at its first step until production signing is
switched on.

1. In SignPath, the project `paperpull` with the GitHub trusted build
   system, the SignPath GitHub App installed for this repository only, and
   the signing policies `test-signing` and `release-signing`.
2. Artifact configurations of these names, each pasted from the file of
   the same name in `packaging/signpath`. `launcher` signs `PaperPull.exe`.
   `installer-len5` to `installer-len9` sign the installer, one for each
   length of the version text, since Inno Setup pads the installer's
   version strings with spaces to fixed slots and SignPath compares them
   exactly. `python packaging/signpath/installer_config.py write` makes
   those files, and the SignPath test workflow checks them against
   installers Inno Setup builds for every length.
3. For the test policy, the repository secret `SIGNPATH_TEST_API_TOKEN`
   and the repository variable `SIGNPATH_TEST_CERT_THUMBPRINT`, the
   thumbprint of SignPath's self-signed test certificate. The
   [SignPath test signing](../.github/workflows/signpath-test.yml)
   workflow uses only these, never runs on a tag and uploads nothing a
   release could take.
4. For production, in the `release` environment, the secret
   `SIGNPATH_API_TOKEN` of a submitter allowed only the `release-signing`
   policy, and the variables `SIGNPATH_RELEASE_SUBJECT` and
   `SIGNPATH_RELEASE_ISSUER`, the production certificate's exact subject
   and issuer as Windows shows them. `gui/updater.py` must accept that
   signer before a release is built, and the workflow checks it does.
5. Last, the variable `SIGNPATH_RELEASE_SIGNING` set to `true` in the
   `release` environment, which is what lets a tag's build ask for a
   production signature.

## Reporting a problem

If a signed binary does not match what this repository builds or the
CPython archive it pins (the signature aside), or if you
believe a release was signed that should not have been, open an issue or
follow [SECURITY.md](../SECURITY.md).
