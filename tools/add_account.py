"""Give a second person their own account in one app, or in every app.

    python tools/add_account.py spouse                   every app under the root
    python tools/add_account.py spouse --app chase       one app
    python tools/add_account.py spouse --owner "Jane Doe" --port-offset 20
    python paperpull.py chase add-account spouse         the same, from the launcher

Each account gets its OWN output folder, browser profile and debugging port,
so progress.json, the CSVs, the PDFs and the sign-in session never mix, and
nothing already downloaded is affected. Its port is the first one from 9400
up that no config beside it names, a range no app comes with, so a provider
set up later never arrives on a person's port. What comes out is a
config.<name>.json beside the app's config.json, which every command then
takes as --config (or as --account through the launcher).

The apps are found the way the launcher finds them, by scanning the root
folder for installs, so there is no list of paths in here to keep current.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import paperpull  # noqa: E402  the launcher's app discovery


def _read_config(path: Path):
    """A config, read as a plain file, never a named pipe, whose open waits
    for good, and on PaperPull Server never through a link left at its
    name, since what it leads to would be copied into the new person's
    config in the shared folder. The desktop's folders are the person's
    alone, and a link there is read as it always was. OSError or
    ValueError for anything else."""
    server = os.environ.get("PAPERPULL_SERVER") == "1"
    before = os.lstat(path) if server else os.stat(path)
    if not stat.S_ISREG(before.st_mode):
        raise OSError("%s is not a plain file" % path)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0)
                 | ((getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)) if server else 0))
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or (server and st.st_nlink > 1):
            raise OSError("%s is not a plain file of its own" % path)
        limit = 4 * 1024 * 1024
        data = f.read(min(st.st_size, limit) + 1)
        if len(data) > limit:
            raise OSError("%s is larger than any config" % path)
        return json.loads(data.decode("utf-8-sig"))


def _write_whole(path: Path, text: str) -> None:
    """text written to path as a new file of its own beside it, under a name
    nobody can guess and opened so it can never be anything already there,
    then moved into the name's place. A link left at the name in PaperPull
    Server's shared folder, with nothing at its end, had the new config
    written through it (a private report of 2026-11-10)."""
    tmp = path.with_name(".%s.%s.part" % (path.name, os.urandom(6).hex()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_BINARY", 0), 0o666)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "", name).lower() or "account2"


def _port_of(url: str) -> int | None:
    m = re.search(r":(\d+)", url or "")
    return int(m.group(1)) if m else None


# The first debugging port a second person is given. The apps' own ports run
# up from 9222, one each, so a person given their app's port plus 10, as
# this did before, could hold the port of an app set up after them
# (E-ZPass's 9274 plus 10 is Interactive Brokers' 9284). A census
# fails once any app's example reaches this, and paperpull_core.ports, which
# tells a person on a shared port where to move, keeps the same number.
PEOPLE_PORTS = 9400


def _panel_port(port: int) -> int:
    """The contributor panel has its own apps folder, so it cannot see
    which ports the installed copy uses. Start its providers at 19222 and
    its other accounts at 19400 so sign-in opens a browser of its own."""
    return port + 10000 if os.environ.get("PAPERPULL_CONTRIB_DIR") else port


def ports_in_use(app_dirs) -> set:
    """Every debugging port a config of these apps names, each app's
    config.json and config.example.json and every account's
    config.<name>.json. Two apps on one port attach to each other's browser,
    and so to the wrong account's session."""
    used = set()
    for app_dir in app_dirs:
        for path in Path(app_dir).glob("config*.json"):
            try:
                cfg = _read_config(path)
            except (OSError, ValueError):
                continue
            port = _port_of(cfg.get("cdp_url") if isinstance(cfg, dict) else "")
            if port:
                used.add(port)
    return used


def _ubuntu_port_taken(port: int) -> bool:
    try:
        from paperpull_core import browser, ubuntu
    except ImportError:
        return False
    return ubuntu.installed() and browser._port_taken(str(port))


def free_cdp_url(app_dir: Path, cdp_url) -> str | None:
    """cdp_url moved up to a port no install beside app_dir uses, or None
    when it can keep its port. The control panel asks this of an install it
    has just made. An app's example port is no other app's, but a second
    person added before PEOPLE_PORTS was given their app's port plus 10,
    moved past only the ports in use then, so it can be the example port of
    an app installed afterwards (E-ZPass's 9274 plus 10 is Interactive
    Brokers' 9284 while IBKR is not installed)."""
    base = _port_of(cdp_url if isinstance(cdp_url, str) else "")
    if not base:
        return None
    here = Path(app_dir).resolve()
    taken = ports_in_use([d for d in paperpull.list_apps(Path(app_dir).parent)
                          if d.resolve() != here])
    port = _panel_port(base)
    while port in taken or _ubuntu_port_taken(port):
        port += 1
    if port == base:
        return None
    return re.sub(r":%d\b" % base, ":%d" % port, cdp_url, count=1)


# What may follow a "~" that stands for the home folder.
_AFTER_HOME = ("", "/", "\\") if os.name == "nt" else ("", "/")


def with_home(value):
    """A folder setting as a run reads it, with a "~" at its start read as
    the home folder, "~" alone or followed by a separator, and anything else
    as it is. A run reads a setting the same way, in
    paperpull_core.storage.with_home, which a test holds this to. Kept here
    too, since this tool runs where no core is beside it."""
    if not isinstance(value, str) or value[:1] != "~" or value[1:2] not in _AFTER_HOME:
        return value
    home = os.path.expanduser(value)
    return value if home == value else os.path.normpath(home)


def output_dir_for(app_dir: Path, cfg: dict, name: str) -> str:
    """The output_dir a second person's config gets, from the first
    person's config. Their folder sits beside the first one's, named for the
    account, the way "Amazon Receipts - spouse" sits beside "Amazon
    Receipts". A packaged install keeps its downloads in the install folder
    itself (output_dir "."), so there the new folder is a sibling of the
    install, written as a relative path so the install can still be moved.
    A first folder under the home folder, "~/Documents/Amazon Receipts" say,
    gives "~/Documents/Amazon Receipts - spouse" (#166). The control panel's
    import asks this too, to read what may already be in that folder before
    it makes the account."""
    raw = cfg.get("output_dir") or "."
    out = Path(raw)
    if (app_dir / with_home(raw)).resolve() == app_dir.resolve():
        return str(Path("..") / f"{app_dir.name} - {name}")
    if out.name == "~":
        # The home folder itself, whose own folder has no name to add to.
        out = Path(with_home(raw))
    return str(out.parent / f"{out.name} - {name}")


def make_config(app_dir: Path, name: str, port_offset: int | None = None,
                owner: str = "", taken: set | None = None) -> Path | None:
    """Write config.<name>.json for one app. Returns its path, or None when
    the app has no config.json yet (it has not been set up). The new port is
    the first in the range for people not in `taken`, which then holds
    it too, so a second account never lands on another app's port, nor on
    the port of an app set up later. Given a `port_offset`, it is the app's
    own port plus that many, moved past `taken`, the rule this used before
    (E-ZPass's 9274 plus 10 was Interactive Brokers' 9284)."""
    base = app_dir / "config.json"
    if not base.is_file():
        return None
    cfg = _read_config(base)

    cfg["owner"] = owner or name.title()   # stamped on every document this account downloads
    cfg["output_dir"] = output_dir_for(app_dir, cfg, name)
    # A documents folder is one person's (#102). Copied, the new person's
    # documents would go into the first person's folder, so the new account
    # starts with its documents in its own folder and gets its own setting.
    cfg.pop("documents_dir", None)
    # So is a folder for each of that person's accounts (#201).
    cfg.pop("account_documents_dirs", None)
    # And the names the first person gave those accounts' files (#281).
    cfg.pop("account_aliases", None)
    cfg["profile_dir"] = str(Path(cfg["output_dir"]) /
                             Path(cfg.get("profile_dir") or "browser-profile").name)
    base = _port_of(cfg.get("cdp_url"))
    if base:
        # The panel's Add a person asks for one app with no set of its own,
        # so the apps beside it are read here.
        port = PEOPLE_PORTS
        if taken is None:
            taken = ports_in_use(list(paperpull.list_apps(Path(app_dir).parent)) + [app_dir])
            port = _panel_port(port)
        if port_offset is not None:
            port = base + port_offset
        while port in taken or port == base or _ubuntu_port_taken(port):
            port += 1
        taken.add(port)
        cfg["cdp_url"] = re.sub(r":%d\b" % base, ":%d" % port, cfg["cdp_url"], count=1)

    dest = app_dir / f"config.{slug(name)}.json"
    _write_whole(dest, json.dumps(cfg, indent=2))
    (app_dir / with_home(cfg["output_dir"])).mkdir(parents=True, exist_ok=True)
    return dest


def add_account(app_dirs: list[Path], name: str, port_offset: int | None = None,
                owner: str = "") -> list[Path]:
    owner = owner or name.title()
    print(f"Creating '{name}' account configs (holder: {owner}):\n")
    made = []
    # Every port the apps beside these already use, the ones not asked for
    # included, so one app's second account is never another app's port.
    neighbors = paperpull.list_apps(Path(app_dirs[0]).parent) if app_dirs else []
    taken = ports_in_use(list(neighbors) + list(app_dirs))
    for app_dir in app_dirs:
        dest = make_config(app_dir, name, port_offset, owner, taken)
        if not dest:
            print(f"  skip (no config.json, run setup first): {app_dir.name}")
            continue
        cfg = _read_config(dest)
        print(f"  {app_dir.name}")
        print(f"     config : {dest.name}")
        print(f"     output : {cfg['output_dir']}")
        if cfg.get("cdp_url"):
            print(f"     port   : {cfg['cdp_url']}")
        made.append(dest)
    print(f"\nDone: {len(made)} config(s).")
    if made:
        label = slug(name)
        first = paperpull._slug(app_dirs[0]) or "<app>"
        print("\nSign in with that account's own browser profile and port, then run:")
        print(f"  python paperpull.py {first} login --account {label}")
        print(f"  python paperpull.py {first} pilot --account {label}")
        print("\nExisting downloads are untouched. The new account writes to its own")
        print("folders, and each account's progress.json is separate.")
    return made


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Add a second account to one app or every app")
    ap.add_argument("name", help="account label, e.g. spouse")
    ap.add_argument("--app", metavar="APP",
                    help="one app (folder name, slug or provider); default is every app")
    ap.add_argument("--root", metavar="DIR", help="folder holding the apps")
    ap.add_argument("--owner", default="",
                    help="account holder's display name (default: the label, capitalized)")
    ap.add_argument("--port-offset", type=int, default=None,
                    help="give each account its app's debugging port plus this many, moved "
                         "past any port another app or account uses, in place of the first "
                         "free port from %d up" % PEOPLE_PORTS)
    args = ap.parse_args(argv)

    root = paperpull.apps_root(args.root)
    if args.app:
        app_dirs = [paperpull.find_app(root, args.app)]
    else:
        app_dirs = paperpull.list_apps(root)
        if not app_dirs:
            print("No apps under %s" % root)
            return 1
    add_account(app_dirs, args.name, args.port_offset, args.owner)
    return 0


if __name__ == "__main__":
    sys.exit(main())
