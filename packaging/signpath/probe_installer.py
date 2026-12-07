"""Writes the release installer's Inno Setup script for any version, around
a stand-in stage, so the SignPath test workflow can compile installers for
versions of every supported length and compare the metadata Inno Setup
writes with the SignPath configurations.

    python packaging/signpath/probe_installer.py <folder> <version>

prints the path of the script. It is the release's own script, from
build_windows.write_inno_script, with only the version and the folder
changed.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "packaging"))

import build_windows  # noqa: E402


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print(__doc__.split("\n\n")[1].strip(), file=sys.stderr)
        return 2
    root, ver = Path(argv[0]).resolve(), argv[1]
    stage = root / "PaperPull"
    stage.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(REPO / "packaging" / "paperpull.ico", stage / "paperpull.ico")
    build_windows.DIST = root
    build_windows.STAGE = stage
    build_windows.version = lambda: ver
    build_windows.say = lambda *a, **k: None
    print(build_windows.write_inno_script())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
