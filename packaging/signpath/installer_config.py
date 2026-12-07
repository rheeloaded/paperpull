"""SignPath artifact configurations for the Inno Setup installer, one for each
length of the version text.

Inno Setup writes the installer's version strings into slots of a fixed size
in its own setup loader and pads each value with spaces to the end of its
slot. So the installer built for 0.73.0 says its product version is
"0.73.0" followed by 44 spaces and its file version "0.73.0.0" followed by
12, and the one for 0.100.0 says "0.100.0" followed by 43 and "0.100.0.0"
followed by 11. SignPath compares those strings exactly, which is what keeps
a signature from going to an installer that says it is something else, and
it trims the spaces off the end of every request parameter. So the padding
cannot travel in the request. It is written into the configuration instead,
and since it depends only on how long the version text is, there is one
configuration for each length, named installer-len<N>, and the workflow asks
for the one that fits.

The one parameter, version, is the release's own version, 0.73.0. The
product version is that, as the in-app update check compares it, and the
file version is its four-part form, "${version}.0" in the configuration.

    python packaging/signpath/installer_config.py slug 0.73.0
    python packaging/signpath/installer_config.py expect 0.73.0
    python packaging/signpath/installer_config.py write
    python packaging/signpath/installer_config.py check

`write` writes the files beside this one, `check` fails when a file differs
from what this module makes, and the core tests run `check`. Each file is
pasted into the SignPath project as an artifact configuration of the same
name, once. The slot sizes were read from installers Inno Setup built on the
runner, and the "Installer metadata" job of the SignPath test workflow
builds installers for versions of every supported length and compares what
Inno Setup wrote with these files, so a new Inno Setup that changes a slot
fails there before any release asks SignPath for a signature.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

PRODUCT_NAME = "PaperPull"
COMPANY_NAME = "TNE Enterprises LLC"

# The size of each slot, in characters, as Inno Setup pads them.
NAME_SLOT = 60
COMPANY_SLOT = 60
PRODUCT_VERSION_SLOT = 50
FILE_VERSION_SLOT = 20

# 1.0.0 is 5 characters and 0.100.100 is 9. Every PaperPull version so far
# is 6, and the next lengths come with 0.100.0 or 0.73.10. A version whose
# length has no file here stops the workflow before it signs anything.
LENGTHS = range(5, 10)

# A release's own version, as its tag and the update check name it. A
# prerelease suffix is never signed.
VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")


def _check_version(version: str) -> str:
    if not VERSION.fullmatch(version):
        raise SystemExit("%r is not a release version such as 0.74.0" % version)
    if len(version) not in LENGTHS:
        raise SystemExit(
            "no installer configuration fits the %d-character version %s. Add %d to"
            " LENGTHS in packaging/signpath/installer_config.py, run it with write,"
            " and paste the new file into SignPath as installer-len%d"
            % (len(version), version, len(version), len(version)))
    return version


def _padded(value: str, slot: int) -> str:
    if len(value) > slot:
        raise SystemExit("%r does not fit Inno Setup's %d-character slot" % (value, slot))
    return value + " " * (slot - len(value))


def slug(version: str) -> str:
    return "installer-len%d" % len(_check_version(version))


def expect(version: str) -> dict:
    """The strings the installer for this version carries, as Windows reads
    them, padding and all."""
    v = _check_version(version)
    return {
        "ProductName": _padded(PRODUCT_NAME, NAME_SLOT),
        "CompanyName": _padded(COMPANY_NAME, COMPANY_SLOT),
        "ProductVersion": _padded(v, PRODUCT_VERSION_SLOT),
        "FileVersion": _padded(v + ".0", FILE_VERSION_SLOT),
    }


def _spaces(n: int) -> str:
    # Written as character references, so an editor, the SignPath portal
    # or a copy and paste cannot drop them unseen.
    return "&#x20;" * n


def config_xml(length: int) -> str:
    if length not in LENGTHS:
        raise SystemExit("%d is not a supported version length" % length)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!-- Made by packaging/signpath/installer_config.py. Do not edit by hand.\n"
        "     For versions of %d characters, such as %s. Inno Setup pads the\n"
        "     installer's product name, company and both versions with spaces\n"
        "     to fixed slots, and SignPath trims spaces from parameters, so the\n"
        "     padding is part of the configuration. -->\n"
        '<artifact-configuration xmlns="http://signpath.io/artifact-configuration/v1">\n'
        "  <parameters>\n"
        '    <parameter name="version" required="true" />\n'
        "  </parameters>\n"
        "  <zip-file>\n"
        '    <pe-file path="PaperPull-setup.exe"\n'
        '             product-name="%s%s"\n'
        '             company-name="%s%s"\n'
        '             product-version="${version}%s"\n'
        '             file-version="${version}.0%s">\n'
        "      <authenticode-sign />\n"
        "    </pe-file>\n"
        "  </zip-file>\n"
        "</artifact-configuration>\n"
    ) % (
        length, _example(length),
        PRODUCT_NAME, _spaces(NAME_SLOT - len(PRODUCT_NAME)),
        COMPANY_NAME, _spaces(COMPANY_SLOT - len(COMPANY_NAME)),
        _spaces(PRODUCT_VERSION_SLOT - length), _spaces(FILE_VERSION_SLOT - length - 2),
    )


def _example(length: int) -> str:
    return {5: "1.0.0", 6: "0.73.0", 7: "0.100.0", 8: "0.100.10", 9: "0.100.100"}[length]


def path_for(length: int) -> Path:
    return HERE / ("installer-len%d.xml" % length)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["slug"] and len(argv) == 2:
        print(slug(argv[1]))
        return 0
    if argv[:1] == ["expect"] and len(argv) == 2:
        print(json.dumps(expect(argv[1])))
        return 0
    if argv == ["write"]:
        for n in LENGTHS:
            path_for(n).write_bytes(config_xml(n).encode("utf-8"))
            print(path_for(n).name)
        return 0
    if argv == ["check"]:
        made = {path_for(n).name for n in LENGTHS}
        # A Windows checkout may turn the line ends into CRLF, which SignPath
        # does not care about, so only they are let through.
        bad = [path_for(n).name for n in LENGTHS
               if not path_for(n).is_file()
               or path_for(n).read_bytes().replace(b"\r\n", b"\n") != config_xml(n).encode("utf-8")]
        extra = sorted(p.name for p in HERE.glob("installer*.xml") if p.name not in made)
        for name in bad:
            print("%s differs from what installer_config.py makes, run it with write" % name)
        for name in extra:
            print("%s is not one of the configurations installer_config.py makes" % name)
        return 1 if bad or extra else 0
    print("usage: installer_config.py slug <version> | expect <version> | write | check",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
