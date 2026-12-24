# Build the Ubuntu desktop package

Build on a clean Ubuntu 24.04 LTS amd64 runner. Use Python 3.12 to run
the build and install `dpkg-dev`, `binutils`, `desktop-file-utils` and
`lintian`. The job has read-only repository access and uploads workflow
artifacts for review.

## Prepare the pinned inputs

The runtime hash and Linux lock are pending. On a network-enabled machine,
open the [python-build-standalone 20261026 release](https://github.com/astral-sh/python-build-standalone/releases/tag/20261026).
Find `cpython-3.12.16+20261026-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz`
in its `SHA256SUMS`, check the matching asset digest, and put that SHA-256
in `PBS_SHA256` in `packaging/build_ubuntu.py`. The builder also checks
cached bytes against the pin. Then resolve and review the Linux lock.

```sh
python packaging/lock.py --linux
python packaging/lock.py --linux --check
```

This installs the pinned uv resolver and resolves binary wheels from
PyPI using the desktop cutoff. Include the hash and
`packaging/requirements-linux-x86_64.txt` in the reviewed source before
building from a clean checkout at the tag matching `VERSION`.

```sh
python packaging/build_ubuntu.py --dry-run
python packaging/build_ubuntu.py
```

The build fetches the Python archive from GitHub and the locked wheels
from PyPI. For an offline build, put the verified archive in
`dist/ubuntu/cache/` and populate `dist/ubuntu/cache/wheels/` on a connected
Noble amd64 machine using Python 3.12.

```sh
python -m pip download --require-hashes --only-binary=:all: \
  -r packaging/requirements-linux-x86_64.txt -d dist/ubuntu/cache/wheels
python packaging/build_ubuntu.py --offline
```

The output is in `dist/ubuntu/artifact/`. It includes the package,
`SHA256SUMS.txt` and `provenance.json`. The record contains the inspected
control fields and ties the bytes to their source and build. Review the
actual dependency floors, runtime and wheel licenses and notices,
corresponding source for the shipped components, and lintian output
before releasing.

## Release checks

The Ubuntu workflow smoke-tests the extracted package, validates the
desktop entry and runs `lintian --fail-on error`. The package ships path-scoped
overrides for the private Python runtime, bundled wheel libraries and
Playwright's CLI, which uses its own Node interpreter.

The publisher checks the selected tag run, its attempt and artifact, the
package checksum, inspected control fields and recorded lock hash.
For regular releases it verifies the uploaded Ubuntu package and checksum
on the draft and verifies the public list after publishing. The public
checksum is named `SHA256SUMS-ubuntu.txt`.
Use a new release version if package bytes need to change.

Complete the [clean Ubuntu desktop VM checks](ubuntu-deb-design.md#clean-ubuntu-2404-lts-desktop-vm)
before the first release. Confirm the graphical installer and its fallback,
dependencies, authorization, application menu and icon, first start,
sample and quit before accepting terms. Confirm Chrome stable under stock
AppArmor and Wayland, separate profiles and loopback debugging, a
synthetic download and reveal, and data retention across upgrade, removal
and reinstall. Also check competing local listeners and XDG paths with
spaces and non-ASCII characters.
