"""Whether the in-app update check of this very release would accept an
installer signed by the given certificate.

    python packaging/signpath/updater_accepts.py "<subject>" "<issuer>"

exits 0 when gui/updater.py's signed_by_publisher takes that subject and
issuer, and 1 saying so when it does not. The release workflow runs it on
the production signature, so no release is built that its own installed
copies would refuse to update to, or would call unsigned.
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "core"))
sys.path.insert(0, str(REPO / "gui"))

import updater  # noqa: E402


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if len(argv) != 2:
        print(__doc__.split("\n\n")[1].strip(), file=sys.stderr)
        return 2
    subject, issuer = argv
    sig = {"status": "Valid", "type": "Authenticode", "subject": subject, "issuer": issuer}
    if updater.signed_by_publisher(sig):
        print("the update check accepts %s, issued by %s" % (subject, issuer))
        return 0
    print("the update check in gui/updater.py does not accept %s, issued by %s. Add the"
          " signer to _SIGNERS and the issuer to _ISSUER before building a release." % (subject, issuer))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
