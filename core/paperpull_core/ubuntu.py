"""Paths and browser checks for the installed Ubuntu package."""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

MARKER = "ubuntu-deb"
CHROME = Path("/usr/bin/google-chrome-stable")
CHROME_BINARY = Path("/opt/google/chrome/chrome")
# More than the kernel lets a program's arguments take (ARG_MAX, 2 MiB on Ubuntu).
CMDLINE_LIMIT = 4 * 1024 * 1024
CHROME_URL = "https://www.google.com/chrome/"
MISSING_CHROME = ("PaperPull uses Google Chrome stable for sign-in on Ubuntu. "
                  "Open Google's page, choose the 64-bit Debian/Ubuntu package, "
                  "and approve its installation in Ubuntu. Then check again.")
OTHER_WINDOW = ("This account's Chrome sign-in window could not be verified. "
                "Close any other PaperPull sign-in window using this port, then open "
                "the sign-in window for this account and try again.")
SANDBOX = ("Chrome could not start its sandbox. Update or reinstall Google Chrome "
           "stable from Google, then try again.")
NO_DEBUGGING = ("Chrome did not open its debugging port. Close the PaperPull sign-in "
                "window and try again. If Chrome is managed, ask your administrator "
                "whether its policy allows remote debugging.")


def installed(root: Path | None = None) -> bool:
    if not sys.platform.startswith("linux"):
        return False
    if root is None:
        executable = Path(sys.executable)
        if executable.parent.name != "bin" or executable.parent.parent.name != "python":
            return False
        root = executable.parents[2]
    return (root / MARKER).is_file()


def xdg(kind: str) -> Path:
    defaults = {"CONFIG": ".config", "DATA": ".local/share", "STATE": ".local/state",
                "CACHE": ".cache"}
    base = Path(os.environ.get(f"XDG_{kind}_HOME", ""))
    if not base.is_absolute():
        base = Path.home() / defaults[kind]
    return base / "paperpull-deb"


def documents() -> Path:
    try:
        result = subprocess.run(["/usr/bin/xdg-user-dir", "DOCUMENTS"], capture_output=True,
                                text=True, timeout=3, check=True)
        folder = Path(result.stdout.rstrip("\n"))
    except (OSError, ValueError, subprocess.SubprocessError):
        folder = Path.home()
    if not folder.is_absolute() or folder == Path.home():
        folder = Path.home() / "Documents"
    return folder / "PaperPull Ubuntu"


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise OSError("PaperPull needs a private directory")
    return path


def chrome() -> str | None:
    """Check the official stable installation, including its real executable."""
    try:
        if (CHROME.resolve() == CHROME_BINARY.with_name("google-chrome")
                and CHROME_BINARY.is_file() and os.access(CHROME_BINARY, os.X_OK)
                and os.access(CHROME, os.X_OK)):
            return str(CHROME)
    except (OSError, RuntimeError):
        pass
    return None


def cdp_port(value) -> int | None:
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/?", str(value))
    port = int(match[1]) if match else 0
    return port if 0 < port <= 65535 else None


def _listeners(proc: Path, port: int) -> set[str]:
    """Find loopback listeners for this port and reject wider bindings."""
    inodes = set()
    for table, loopback in (("tcp", "0100007F"), ("tcp6", "00000000000000000000000001000000")):
        for line in (proc / "net" / table).read_text().splitlines()[1:]:
            fields = line.split()
            address, _, number = fields[1].partition(":")
            if fields[3] != "0A" or int(number, 16) != port:
                continue
            if address != loopback or int(fields[7]) != os.getuid():
                return set()
            inodes.add("socket:[%s]" % fields[9])
    return inodes


def _switches(cmdline: bytes) -> list[bytes]:
    args = cmdline.rstrip(b"\0").split(b"\0")
    if len(args) > 1:
        return args[1:args.index(b"--")] if b"--" in args else args[1:]

    # Chrome can rewrite its title as one argument. PaperPull passes the
    # port switch right after the profile. Keep everything between them in
    # the path, which can itself contain spaces followed by dashes.
    title, end, _ = args[0].rpartition(b" -- ")
    before, profile_flag, rest = (title if end else args[0]).partition(b" --user-data-dir=")
    if not profile_flag or before.endswith(b" --") or b" -- " in before:
        return []
    profile, port_flag, after = rest.rpartition(b" --remote-debugging-port=")
    switches = re.split(rb" (?=--)", before)[1:]
    switches.append(profile_flag[1:] + (profile if port_flag else rest))
    if port_flag:
        switches.extend(re.split(rb" (?=--)", port_flag[1:] + after))
    return switches


def listener_pid(profile: Path, port: int, proc: Path = Path("/proc"), *,
                 launch_pid: int | None = None) -> int | None:
    """Match the listening socket to Chrome for this profile."""
    try:
        want = _listeners(proc, port)
        if not want:
            return None
        if launch_pid is None:
            flags = [os.fsencode(f"--user-data-dir={profile.resolve()}"),
                     f"--remote-debugging-port={port}".encode()]
        for process in sorted(proc.iterdir()):
            if not process.name.isdecimal():
                continue
            try:
                if process.stat().st_uid != os.getuid():
                    continue
                # An apt upgrade of Chrome leaves a running window's binary
                # marked deleted. It is still the Chrome this profile opened.
                exe = str((process / "exe").readlink())
                if exe.removesuffix(" (deleted)") != str(CHROME_BINARY):
                    continue
                pid = int(process.name)
                if launch_pid is not None:
                    # The launcher starts Chrome in a fresh session with the
                    # requested profile. Its descendants inherit that session.
                    if os.getsid(pid) != launch_pid:
                        continue
                else:
                    cmdline = process / "cmdline"
                    if not cmdline.is_file():
                        continue
                    # A command line is at most a few pages. The kernel gives
                    # its size as 0, so the read itself holds the bound.
                    with open(cmdline, "rb") as fh:
                        switches = _switches(fh.read(CMDLINE_LIMIT))
                    if any([a for a in switches if a.startswith(flag.split(b"=")[0])] != [flag]
                           for flag in flags):
                        continue
                held = set()
                for fd in sorted((process / "fd").iterdir()):
                    try:
                        held.add(str(fd.readlink()))
                    except FileNotFoundError:
                        continue
                if want <= held:
                    return pid
            except OSError:
                continue
    except (OSError, ValueError, IndexError, RuntimeError):
        pass
    return None


def cdp_session(profile: Path, port: int, *, launch_pid: int | None = None) -> str | None:
    """Return the browser's local WebSocket URL after proving listener ownership."""
    from .browser import open_local
    pid = listener_pid(profile, port, launch_pid=launch_pid)
    if pid is None:
        return None
    try:
        with open_local(f"http://127.0.0.1:{port}/json/version", timeout=1) as answer:
            info = json.loads(answer.read(65536))
        url = info.get("webSocketDebuggerUrl", "")
        parsed = urlsplit(url)
        if (info.get("Browser", "").startswith("Chrome/") and parsed.scheme == "ws"
                and parsed.netloc == f"127.0.0.1:{port}"
                and re.fullmatch(r"/devtools/browser/[a-zA-Z0-9-]+", parsed.path)
                and not parsed.query and not parsed.fragment
                and listener_pid(profile, port, launch_pid=launch_pid) == pid):
            return url
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None
