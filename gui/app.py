r"""Receipt & Statement Downloaders - local control panel.

A tiny FastAPI app that discovers the downloader apps, lists their accounts,
and runs an action (Login / Discover / Pilot / Run All / Resume / Verify / Diagnose),
streaming the live output to the browser. It only ever runs the predefined
per-app commands - nothing from user input is passed to a shell.

Run it:  python -m uvicorn app:app --port 8765   (or use run_gui.bat)
Then open http://127.0.0.1:8765

Where it looks for the downloaders, most specific first:

  APPS_ROOT environment variable   the override, for running from the repo
  the settings file                 what you chose the first time it ran,
                                    changeable from the page
  ../apps                           the repo layout

An installed copy has no ../apps, so the first time it runs the page asks for
the folder that already holds your downloaders and remembers it. Nothing is
moved or copied, and the old way of running them keeps working alongside.

  set APPS_ROOT=C:\path\to\Receipt and Statement Downloader
"""
from __future__ import annotations

import ast
import asyncio
import base64
import csv
from functools import lru_cache
import io
import hashlib
import html
import json
import logging
import mimetypes
import os
from datetime import date, datetime, timedelta
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sysconfig
import tempfile
import threading
import urllib.parse
import urllib.request
import zipfile
import time
from typing import Annotated, List, Optional
import sys
from pathlib import Path

import run_result
from paperpull_core import ubuntu

from anyio import from_thread, sleep as async_sleep, to_thread
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import MutableHeaders

# PaperPull targets Python 3.11+ (README, and core/pyproject.toml's
# requires-python). Nothing here declared that, so a reader - or a scanner -
# landing in this file had no way to know which version it is written against.
# Say it once, and fail with a sentence rather than something obscure.
if sys.version_info < (3, 11):
    raise SystemExit(
        "PaperPull needs Python 3.11 or newer; this is "
        f"{sys.version_info.major}.{sys.version_info.minor}.")

HERE = Path(__file__).resolve().parent
try:
    VERSION = (HERE.parent / "VERSION").read_text(encoding="utf-8").strip()
except Exception:
    VERSION = "0.1.0"

# The branch and commit of the checkout the panel runs from, for a developer
# with several worktrees to see which one this page is. Nothing in PaperPull
# Server or the built package, which run no checkout of their own.
_DEV_INFO_CACHE: Optional[tuple[float, Optional[dict]]] = None


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(repo_dir), capture_output=True,
                          text=True, timeout=1, check=False)


def _dev_info(force_refresh: bool = False) -> Optional[dict]:
    """The branch and commit of the git checkout the panel runs from, and
    whether it has changes, or None on PaperPull Server, in the built
    package, outside a checkout, and whenever git is missing or fails. Never
    its folder, since a path names whose computer it is, and the page is
    what a screenshot in an issue shows."""
    global _DEV_INFO_CACHE
    if server_mode.enabled() or _is_packaged():
        return None

    now = time.time()
    if not force_refresh and _DEV_INFO_CACHE is not None and (now - _DEV_INFO_CACHE[0]) < 2.0:
        return _DEV_INFO_CACHE[1]

    repo_dir = HERE.parent
    # A file in a worktree, a folder in a plain checkout.
    if not (repo_dir / ".git").exists():
        _DEV_INFO_CACHE = (now, None)
        return None

    try:
        # A .git that git cannot read, a worktree's copied without its
        # repository say, is no checkout to name.
        head = _git(repo_dir, "rev-parse", "--short", "HEAD")
        commit = head.stdout.strip() if head.returncode == 0 else ""
        if not commit:
            info = None
        else:
            branch = (_git(repo_dir, "branch", "--show-current").stdout.strip()
                      or _git(repo_dir, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
                      or "HEAD")
            # Without the index's lock, which a git working in this checkout
            # at that moment would otherwise find taken.
            status = _git(repo_dir, "--no-optional-locks", "status", "--porcelain")
            info = {
                "branch": branch,
                "commit": commit,
                "clean": status.returncode == 0 and not status.stdout.strip(),
            }
    except Exception:
        info = None

    _DEV_INFO_CACHE = (now, info)
    return info


# -- where the downloaders live ----------------------------------------------
#
# Three sources, most specific first.
#
#   APPS_ROOT environment variable   the override, for running from the repo
#   the settings file                 what the person chose the first time the
#                                     panel ran, and can change from the page
#   apps/ beside this file            the repo layout, for a checkout
#
# An installed copy of this panel has no apps/ beside it, so without the
# settings file it would show an empty list and a hint to set an environment
# variable, which is not something to ask of somebody who just ran an
# installer. The page asks for the folder instead, once, and remembers it.
# Pointing at the folder they already have means nothing moves, nothing is
# migrated, and the old way of running things keeps working alongside.

_DEFAULT_ROOT = HERE.parent / "apps"


def _ubuntu() -> bool:
    # An open Ubuntu host keeps using its own paths after removal.
    return _ubuntu_quit is not None or ubuntu.installed(HERE.parent)


def _settings_path() -> Path:
    """Per-user, per-platform, and never inside the install folder, so an
    upgrade that replaces the program does not lose the choice.

    On Windows that means Roaming AppData. Local AppData is where the
    installer puts the program itself, and the file sat beside it for two
    releases, surviving only because nothing happened to delete it. A file
    from there is moved across the first time this runs."""
    # The installed Ubuntu package keeps to its own folders. A contributor
    # panel runs from a checkout.
    if _ubuntu():
        return ubuntu.xdg("CONFIG") / "settings.json"
    if folder := os.environ.get("PAPERPULL_CONTRIB_DIR"):
        return Path(folder).expanduser() / "settings.json"
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        new = base / "PaperPull" / "settings.json"
        old = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") \
            / "PaperPull" / "settings.json"
        if not new.exists() and old.is_file():
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(old), str(new))
            except OSError:
                return old
        return new
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "PaperPull" / "settings.json"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") \
        / "paperpull" / "settings.json"


def _read_settings(strict: bool = False) -> dict:
    """The settings, {} when they cannot be read. With `strict`, {} only
    for a file that is not there, and an unreadable, undecodable or invalid
    one raises OSError, so a change is never made on top of one it could not
    read."""
    try:
        raw = json.loads(_settings_path().read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        # UnicodeDecodeError is a ValueError, and so is bad JSON.
        if strict:
            raise OSError("not settings") from None
        return {}
    if not isinstance(raw, dict):
        if strict:
            raise OSError("not settings")
        return {}
    return raw


def _write_settings(data: dict) -> None:
    if _ubuntu_install_message():
        raise OSError("PaperPull's installation changed")
    p = _settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(p)


# Held while the settings file is read, changed and written back. The file is
# written by several endpoints, and each keeps what another wrote meanwhile
# only if it reads inside the lock and writes back only what it changed.
_SETTINGS_WRITES = threading.RLock()


def _update_settings(change) -> bool:
    """Read the settings again inside the lock, let `change(data)` set or
    drop the keys it means to, and write the file. Nothing is written when
    `change` returns False. OSError when the file cannot be written."""
    with _SETTINGS_WRITES:
        try:
            data = _read_settings_whole()
            if change(data) is False:
                return False
            _write_settings(data)
        except OSError:
            # Fixed words, since the error names the settings file's path.
            raise OSError("the settings file could not be read or written") from None
        return True


def _read_settings_whole() -> dict:
    return _read_settings(strict=True)


def apps_root() -> Path:
    if _SAMPLE is not None:
        return _SAMPLE
    if _ubuntu():
        return ubuntu.xdg("DATA") / "apps"
    env = os.environ.get("APPS_ROOT")
    if env:
        return Path(env).expanduser()
    saved = _read_settings().get("apps_root")
    if saved:
        return Path(saved).expanduser()
    if os.environ.get("PAPERPULL_CONTRIB_DIR"):
        return _settings_path().parent / "apps"
    if _is_packaged():
        # Never inside the bundle. On macOS that is a folder under
        # /Applications the system will not let anything write into, and on
        # either platform an upgrade replaces it.
        return Path.home() / "Documents" / "PaperPull"
    return _DEFAULT_ROOT


def root_source() -> str:
    if _SAMPLE is not None:
        return "sample"
    if _ubuntu():
        return "package"
    if os.environ.get("APPS_ROOT"):
        return "environment"
    if _read_settings().get("apps_root"):
        return "settings"
    return "default"


def fresh_checkout() -> bool:
    """Whether this is a source checkout nobody has set up yet. Its apps/
    folder holds the provider templates, which look like installs: somebody
    following the README's quick start landed on every provider "Not
    started", without the welcome the README promises, and a run would have
    written PDFs and browser profiles into the git tree. Somebody already
    running from apps/ has a config.json in one of them, and keeps doing so."""
    if root_source() != "default" or _is_packaged() or server_mode.enabled():
        return False
    try:
        return not any((d / "config.json").is_file() for d in _DEFAULT_ROOT.iterdir() if d.is_dir())
    except OSError:
        return False


# Said when a fresh checkout's apps/ is chosen as the PaperPull folder, from
# the welcome, Settings or a history import (_in_fresh_checkout_apps).
CHECKOUT_APPS = ("PaperPull's own apps folder holds each provider's template, not your documents, so "
                 "neither it nor a folder inside it can be your PaperPull folder. Choose another "
                 "folder, such as one in Documents.")


def _in_fresh_checkout_apps(root) -> bool:
    """Whether `root` is a fresh checkout's apps/ (fresh_checkout) or a folder
    inside it. Chosen as the PaperPull folder, its templates would read as
    providers already set up, and each sign-in and document would go into
    the git tree."""
    if not fresh_checkout():
        return False
    try:
        return Path(root).expanduser().resolve().is_relative_to(_DEFAULT_ROOT.resolve())
    except (OSError, ValueError):
        return False


# -- the sample archive -------------------------------------------------------
#
# A folder of invented statements and receipts, written on request rather
# than carried around, so somebody who has just installed the program can
# see a filled Status tab and build both spreadsheets before deciding
# whether to point this at a bank.
# It is also the only way to see the program work without an account, which
# is what a reviewer with no account of their own needs.
#
# Looking at it is a mode this process is in, not a saved setting. Nothing
# is written to the settings file, and restarting the panel leaves it.

_SAMPLE: Optional[Path] = None


def _sample_builder() -> Optional[Path]:
    """tools/make_sample.py, which writes the archive rather than the
    archive itself being carried around. It is a few hundred lines of plain
    Python against a fixed seed, so the same folder comes out every time,
    and the repository never has to hold a tree of files that look exactly
    like the real statements .gitignore exists to keep out."""
    for cand in (HERE.parent / "tools" / "make_sample.py",
                 HERE / "make_sample.py"):
        if cand.is_file():
            return cand
    return None


def _sample_dest() -> Path:
    """Where the sample lives once built. Beside the settings file, because
    the install folder is replaced by an upgrade and macOS will not let
    anything write inside it, and spreadsheets get built into this."""
    return _settings_path().parent / "sample"


def _open_sample() -> Path:
    """Build the sample once, and answer with it."""
    dest = _sample_dest()
    if (dest / "README.txt").is_file():
        return dest
    builder = _sample_builder()
    if builder is None:
        raise HTTPException(500, "This copy of PaperPull has no sample archive. Download PaperPull again to repair it.")
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    import importlib.util
    try:
        spec = importlib.util.spec_from_file_location("paperpull_make_sample", builder)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.build(dest)
    except Exception as e:
        shutil.rmtree(dest, ignore_errors=True)
        raise HTTPException(500, "Could not build the sample archive (%s)." % e)
    return dest


def _looks_like_installs(root: Path) -> int:
    """How many app folders sit directly under root. Zero means this is not
    the folder, or not yet."""
    if not root.is_dir():
        return 0
    n = 0
    try:
        for d in root.iterdir():
            if d.is_dir() and _entry_script(d):
                n += 1
    except OSError:
        return 0
    return n
# Resolved once. Importing by path is not free and the panel can be
# refreshed repeatedly. False means looked for and not found.
_STATUS_MOD = None
_EXPORT_MOD = None
_LAST_EXPORT = None     # path of the spreadsheet this panel wrote last, for Reveal
# The transactions spreadsheets being built now, by the mark each build's
# program is given. That program is the panel's own child, which Restart and
# update would cut off, so the restart waits while any is built
# (_what_an_exit_would_cut).
_BUILDING: set = set()
# Apps with a downloader process alive right now. Removing one of these
# would pull the folder out from under a run.
_RUNNING: set = set()

# action -> argparse flags. run_all / resume get --yes so they don't block on a
# confirmation prompt. Login is resolved per-app (open-browser vs login).
ACTIONS = {
    "login":    {"label": "Login",    "flags": ["__LOGIN__"]},
    "discover": {"label": "Discover", "flags": ["--discover"]},
    "pilot":    {"label": "Pilot",    "flags": ["--pilot"]},
    "resume":   {"label": "Resume",   "flags": ["--resume", "--yes"]},
    "all":      {"label": "Run All",  "flags": ["--all", "--yes"]},
    "verify":   {"label": "Verify",   "flags": ["--verify"]},
    # Reads the provider's page and writes a survey to Diagnostics. Downloads
    # nothing. It is how a provider built without an account gets tested by
    # someone who has one, and how a broken one gets repaired.
    "diagnose": {"label": "Diagnose", "flags": ["--diagnose"]},
    # Watches one signed-in page while the person clicks their way to a
    # document, and writes what they did to Diagnostics. Downloads nothing
    # and captures no keystroke. It is the one-round version of Diagnose:
    # a survey guesses which control matters, a recording knows.
    "record": {"label": "Record", "flags": ["--record"]},
    # Renaming what is already downloaded, so a naming improvement reaches
    # the files you already have without asking the provider for them
    # again. Two buttons because it is two steps: the first one changes
    # nothing and prints what it would do, the second does it. A panel
    # with one button would show a preview and leave nowhere to go.
    "rename": {"label": "Rename preview", "flags": ["--rename"]},
    "rename_apply": {"label": "Apply renames", "flags": ["--rename", "--apply"]},
    # Moving the documents an account saved before it had a documents folder
    # into that folder (#102). The app's own Rename does it, told to by the
    # environment (core renaming.MOVE_DOCUMENTS_ENV), so it keeps every rule
    # a rename keeps and every app moves alike. A preview first, as above.
    "move_documents": {"label": "Preview move", "flags": ["--rename"],
                       "env": {"PAPERPULL_MOVE_DOCUMENTS": "1"}},
    "move_documents_apply": {"label": "Move documents", "flags": ["--rename", "--apply"],
                             "env": {"PAPERPULL_MOVE_DOCUMENTS": "1"}},
}
# The actions for when something is off, kept behind a "more" link so the
# main panel stays the four a normal day needs. Verify re-checks saved PDFs,
# Diagnose surveys the page. Both are harmless and both are rarely wanted.
MORE_ACTIONS = ("verify", "diagnose", "record", "rename", "rename_apply",
                "move_documents", "move_documents_apply")
# The actions that finish on their own when the page that started them goes,
# since each moves files and then writes the ledgers that name them (#102).
# Review Names applying its new names is one too. It writes each receipt's
# new name into the ledgers just after it renames that file, so a stop there
# leaves that receipt's records naming a file that has moved. Each is local
# and bounded, asks nothing and holds nothing but the account's own claim
# here, so it always comes to its end. PaperPull.app waits for each before a
# quit stops the panel (/api/finishing), and the page offers no Stop for them.
FINISHED_WHEN_LEFT = ("rename_apply", "move_documents_apply", "review_names")
# An app's own script, never a hidden file. A Mac writing to a network
# drive or a disk it does not format itself leaves "._ally_docs.py" beside
# ally_docs.py, a few bytes of its own about the file, and that sorts first,
# so Login on a server whose apps sit on such a drive ran it and Python
# refused its null bytes (#76).
ENTRY_RE = re.compile(r"[^.].*_(receipts|docs)\.py$")

# Every app takes the same three scope flags. The panel passes them through
# on any run except Login, which has nothing to scope. A scoped run skips the
# years outside its window on providers with a year picker (see
# paperpull_core.scope), and the apps filter what they found by date either
# way. Unscoped is the default and still walks everything.
_YEAR_RE = re.compile(r"^(19|20)\d{2}$")
_DATE_RE = re.compile(r"^(19|20)\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")


def _scope_flags(year: str = "", start: str = "", end: str = "") -> list:
    """argparse flags for the scope the page asked for, or [] for unscoped.
    Anything that is not a plain year or an ISO date is refused rather than
    passed on to a subprocess command line."""
    year, start, end = (year or "").strip(), (start or "").strip(), (end or "").strip()
    if year and not _YEAR_RE.match(year):
        raise HTTPException(400, "Choose a year with four digits.")
    for label, value in (("From", start), ("To", end)):
        if value and not _DATE_RE.match(value):
            raise HTTPException(400, f"The {label} date is not a date. Pick one from the calendar.")
    if start and end and start > end:
        raise HTTPException(400, "The From date is after the To date.")
    flags = []
    if year:
        flags += ["--year", year]
    if start:
        flags += ["--start-date", start]
    if end:
        flags += ["--end-date", end]
    return flags


# Download again. Every app takes --redownload, which makes it go through
# every document in scope again, the ones it already downloaded included,
# and fetch again each one whose file is gone. A file still there is never
# overwritten. Most apps save a second copy beside it under a name of its
# own, and Target leaves an invoice still on file as it is. Downloads are
# otherwise remembered for good, so somebody who deleted their PDFs after
# importing them elsewhere has no other way to get them back.
#
# The panel adds the flag to Pilot and Run All only, only to a run scoped to
# a year or to both a start and an end date, so a whole history is never
# asked for again by accident, and only when the request says the person
# agreed to the page's question. Both arrive as JSON true in a POST body,
# never as text, and what reaches the app is this one fixed flag.
REDOWNLOAD_FLAG = "--redownload"
REDOWNLOAD_ACTIONS = ("pilot", "all")


def _redownload_ok(action: str, scope_flags, redownload, confirmed) -> bool:
    """Whether a run may download again. False when it did not ask, True
    when it asked and may, and a refusal saying why for anything else."""
    if redownload is False:
        return False
    if redownload is not True:
        raise HTTPException(400, "redownload is true or false")
    if server_mode.enabled():
        # PaperPull Server hands every file a run saves to its plug-ins as
        # a new document, and the Paperless one copies each into Paperless.
        # Downloading again there would send Paperless every document in the
        # range a second time, so the server does not offer it.
        raise HTTPException(404, "Restore deleted files is not offered on PaperPull "
                                 "Server, since each copy would go to Paperless a "
                                 "second time.")
    if action not in REDOWNLOAD_ACTIONS:
        raise HTTPException(400, "Restore works only with Get new documents or Try the newest few.")
    # One date alone is open at its other end, and From 1990 or To today is
    # a whole history, so it takes a year or both ends.
    chosen = {flag for flag in scope_flags if flag.startswith("--")}
    if "--year" not in chosen and not {"--start-date", "--end-date"} <= chosen:
        raise HTTPException(400, "Choose a year, or both a From and a To date, so a "
                                 "whole history is never downloaded again by "
                                 "accident.")
    if confirmed is not True:
        raise HTTPException(400, "Confirm the restore in its dialog first.")
    return True


# What a run asked for in a body holds, and of what kind. Anything else is
# refused, so a body cannot carry more than the page itself sends.
_RUN_TEXT = ("app", "account", "action", "year", "start", "end")
_RUN_CHOICES = ("redownload", "confirmed")


def _run_request(body) -> dict:
    """The run a JSON body asks for, each field checked for its kind."""
    if not isinstance(body, dict):
        raise HTTPException(400, "expected a JSON object")
    if set(body) - set(_RUN_TEXT) - set(_RUN_CHOICES):
        raise HTTPException(400, "a run's body holds only app, account, action, year, "
                                 "start, end, redownload and confirmed")
    asked = {"account": "primary", "year": "", "start": "", "end": "",
             "redownload": False, "confirmed": False}
    for key in _RUN_TEXT:
        if key in body:
            if type(body[key]) is not str:
                raise HTTPException(400, "%s is text" % key)
            asked[key] = body[key]
    for key in _RUN_CHOICES:
        if key in body:
            if type(body[key]) is not bool:
                raise HTTPException(400, "%s is true or false" % key)
            asked[key] = body[key]
    for key in ("app", "action"):
        if not asked.get(key):
            raise HTTPException(400, "a run needs its %s" % key)
    return asked


def _omit_access_query(record: logging.LogRecord) -> bool:
    """Keep request paths in the access log without their private fields."""
    # The formatter receives the address as a separate argument.
    # Refuse a record in an unfamiliar format since it may carry the query.
    if (record.msg != '%s - "%s %s HTTP/%s" %d'
            or not isinstance(record.args, tuple) or len(record.args) != 5):
        return False
    client, method, target, version, status = record.args
    if not isinstance(target, str):
        return False
    record.args = (client, method, target.partition("?")[0], version, status)
    return True


# A request target ("/path?query"), alone or inside a request line.
_QUERIED_TARGET = re.compile(r"((?:[A-Z]+ )?/[^\s?]*)\?\S*( HTTP/[0-9.]+)?")


def _omit_websocket_query(record: logging.LogRecord) -> bool:
    """Keep handshake paths in the log without their private fields."""
    if record.msg not in ('%s - "WebSocket %s" [accepted]',
                          '%s - "WebSocket %s" 403',
                          '%s - "WebSocket %s" %d'):
        # The websockets library is handed this logger too, and at debug
        # level writes the request line it was sent.
        if isinstance(record.args, tuple):
            if record.msg == "< GET %s HTTP/1.1":
                record.args = tuple(a.partition("?")[0] if isinstance(a, str) else a
                                    for a in record.args)
            else:
                record.args = tuple(
                    _QUERIED_TARGET.sub(r"\1\2", a)
                    if isinstance(a, str) and _QUERIED_TARGET.fullmatch(a) else a
                    for a in record.args)
        return True
    if not isinstance(record.args, tuple) or len(record.args) < 2:
        return False
    client, target, *rest = record.args
    if not isinstance(target, str):
        return False
    record.args = (client, target.partition("?")[0], *rest)
    return True


def _omit_trace_query(record: logging.LogRecord) -> bool:
    """Keep the trace scope's query out of the log."""
    if record.msg == "%s [%d] Started scope=%s":
        prefix, number, scope = record.args
        if scope.get("query_string"):
            record.args = (prefix, number, dict(scope, query_string=b""))
    return True


logging.getLogger("uvicorn.access").addFilter(_omit_access_query)
logging.getLogger("uvicorn.error").addFilter(_omit_websocket_query)
logging.getLogger("uvicorn.asgi").addFilter(_omit_trace_query)


# FastAPI serves /docs, /docs/oauth2-redirect, /redoc and /openapi.json
# unless it is told not to. /docs and /redoc load their script from
# cdn.jsdelivr.net, so opening either one ran another site's script as the
# panel's own page, and a script on the panel's own page can start a run.
# Nothing in PaperPull uses any of the four, so the panel goes without
# them, and PaperPull Server with it, since it serves this same app.
app = FastAPI(title="PaperPull", docs_url=None, redoc_url=None, openapi_url=None)

# PaperPull Server's sign-in, its gate and its browser screen. They do
# nothing unless PAPERPULL_SERVER=1, which only the server image sets.
import server_mode  # noqa: E402
import updater  # noqa: E402

server_mode.install(app)

# The panel runs the apps' commands, so it answers only what its own page
# asked for. A request has to pass three checks.
#
#   The Host header names one of the addresses the panel is served on. A
#   website can point a name of its own at 127.0.0.1 (DNS rebinding), and the
#   browser then takes that site's page for the panel's own, so every check
#   after this one sees a request from the panel's page. Only the name the
#   request was made to tells the two apart.
#
#   Sec-Fetch-Site, which every current browser sends and no page can set,
#   says same-origin. It says none when the browser opened the address by
#   itself, typed in or from a link in an email, and only a page is opened
#   that way, so the API refuses it.
#
#   Origin and Referer, when sent, name the very address the request was
#   made to.
#
# There is no CORS middleware, so another site's script cannot read an answer
# either, and no page of another site may show the panel in a frame of its
# own (NotInAFrame).

# The names the desktop panel is served on. Every launcher binds 127.0.0.1
# and opens http://127.0.0.1 at its port, and localhost is this computer by
# its other name.
_OWN_NAMES = {"127.0.0.1", "localhost", "::1"}
_HOST_RE = re.compile(r"^(\[[0-9a-f:.]+\]|[a-z0-9._-]+)(:[0-9]{1,5})?$")


def _host_name(value) -> str:
    """The name in a Host header, in lower case and without its port, or ""
    when the header is not a plain name or address."""
    m = _HOST_RE.match((value or "").strip().lower())
    return m.group(1).strip("[]") if m else ""


def _host_allowed(value) -> bool:
    """Whether a request was made to one of the panel's own addresses.
    PaperPull Server is reached by the NAS's address and names, so it keeps
    a list of its own (server_mode.host_allowed)."""
    name = _host_name(value)
    if server_mode.enabled():
        return server_mode.host_allowed(name)
    return name in _OWN_NAMES


def _same_origin_only(request: Request) -> None:
    """Refuse anything a different site set off, and anything the browser
    opened by itself.

    Origin and Referer answer this whenever they are sent, and a page can
    arrange for neither to be. An <img> does not carry an Origin, and a
    page that declares `no-referrer` strips the other, which left a plain
    GET able to reach this panel from a website somebody was merely
    visiting. /api/run is a GET, and it starts a download.

    Sec-Fetch-Site is the one that closes it. Every current browser sends
    it on every request, page script cannot set it, and it says plainly
    where the request came from, same-origin for the panel's own page and
    cross-site for somebody else's. It says none when the browser opened
    the address by itself, for an address typed into the bar or a link
    opened from an email, a chat or a PDF, and such a request carries no
    Origin or Referer either. The panel's own page never asks for the API
    that way, since its script uses fetch and EventSource, and the
    download buttons of PaperPull Server send the page to an address by
    script, which the browser marks same-origin. So none is refused here,
    where it let such a link start a run, and only the pages a browser
    opens by their address take it. The header is absent from curl and
    from browsers old enough not to know it, Safari before 16.4 among
    them, and those are allowed through on the desktop, because the header
    being missing is not the same as it saying cross-site. PaperPull Server
    reached over plain HTTP gets no Sec-Fetch-Site from any browser, so
    there a request has to carry an Origin or a Referer naming the panel
    (server_mode.names_nothing).

    None of that tells the panel's page from a page that pointed a name of
    its own at this computer, since the browser takes the two for one
    origin. The Host header does, so it has to be one of the panel's own
    addresses, and Origin and Referer have to name that very address, the
    port included, on the desktop and on PaperPull Server alike
    (server_mode.same_origin). An Origin of null, which a browser sends for
    a page that keeps its address to itself, and an empty one name no
    address at all, so both are refused, where the empty host they parse
    to used to pass for this computer.
    """
    headers = {k.lower(): v for k, v in request.headers.items()}
    if not (_host_allowed(headers.get("host")) and server_mode.same_origin(headers)):
        # The one refusal a person meets by doing something ordinary,
        # opening an address of the API by hand, so it says why.
        if ((headers.get("sec-fetch-site") or "").strip().lower() == "none"
                or (server_mode.enabled() and server_mode.names_nothing(headers))):
            raise HTTPException(403, "only the panel's own page asks for this, never a link "
                                     "or an address typed in")
        raise HTTPException(403, "cross-origin request refused")


class OwnAddressOnly:
    """Every request, to a page, a file or the Browser Screen alike, has to
    be made to one of the panel's own addresses, and any other is refused
    before the rest of the panel sees it. _same_origin_only asks again for
    the API, so neither check depends on the other being in place."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        hosts = [v.decode("latin-1") for k, v in scope.get("headers") or [] if k.lower() == b"host"]
        if len(hosts) == 1 and _host_allowed(hosts[0]):
            return await self.app(scope, receive, send)
        if scope["type"] == "websocket":
            await receive()
            await send({"type": "websocket.close", "code": 1008})
            return
        said = _not_its_address(hosts[0] if len(hosts) == 1 else "", scope).encode("utf-8")
        await _read_what_was_sent(receive)
        await send({"type": "http.response.start", "status": 400,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                (b"content-length", str(len(said)).encode()),
                                (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": said})


_REFUSED_BODY_READ = 64 * 1024
_REFUSED_BODY_WAIT = 5.0


async def _read_what_was_sent(receive) -> None:
    """Take in the body of a request about to be refused, a form a page
    posted for one, before the refusal is sent. Answered with its body
    still on the way, the connection is closed under it, and Windows
    meets the body arriving at a closed connection by tearing the
    connection down, the refusal it had not yet read with it, so the page
    was left with a broken connection where it was owed the reason.
    Nothing in the body is kept or looked at. Only so much is taken in and
    only for so long, so that a body larger than a form, or one that stops
    coming, is left to the connection's closing rather than holding the
    refusal back."""
    taken = 0
    try:
        async with asyncio.timeout(_REFUSED_BODY_WAIT):
            while taken < _REFUSED_BODY_READ:
                message = await receive()
                if message["type"] != "http.request":
                    return
                taken += len(message.get("body", b""))
                if not message.get("more_body"):
                    return
    except TimeoutError:
        return


def _not_its_address(host: str, scope) -> str:
    """What a request made to another address is told, which says what the
    right one is and nothing about the person."""
    if server_mode.enabled():
        return server_mode.not_its_name(_host_name(host))
    server = scope.get("server") or ()
    port = ":%d" % server[1] if len(server) > 1 and isinstance(server[1], int) else ""
    return ("This is PaperPull's control panel. It answers only at http://127.0.0.1%s "
            "and http://localhost%s, on this computer.\n" % (port, port))


def _frameable(path: str) -> bool:
    """Whether a page of the panel's own may show this answer in a frame,
    noVNC's files and the Browser Screen asking for the password again,
    which the panel's docked sign-in window shows in place of noVNC."""
    return path.startswith("/screen/novnc/") or path == "/screen/again"


class NotInAFrame:
    """No page of another site may show the panel inside one of its own,
    where a click it asks for could land on Run All instead. Every answer
    the panel makes says so, X-Frame-Options for older browsers and
    frame-ancestors for the rest, in a policy of its own beside any the
    answer already carries. noVNC's page alone may be framed by a page of
    the panel's own, since the Browser Screen of PaperPull Server is that
    page in a frame, and so may what stands in its place there."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        own = _frameable(scope.get("path", ""))

        async def framed(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                headers["X-Frame-Options"] = "SAMEORIGIN" if own else "DENY"
                headers.append("Content-Security-Policy",
                               "frame-ancestors 'self'" if own else "frame-ancestors 'none'")
            await send(message)

        await self.app(scope, receive, framed)


# The answers the same for everyone, which a browser may keep, the icon for
# a day, noVNC's files while they are still the image's.
_ANYONES = "/favicon.ico"
_ANYONES_UNDER = ("/screen/novnc/",)


class KeptPrivate:
    """Every answer the panel makes says two things more. nosniff, so a
    browser takes a file for the kind its answer names and never runs one
    as a script or shows it as a page because its bytes look like one. And
    no-store, so no browser or proxy keeps a copy of a page, a record, a
    spreadsheet or a download to show later, after a sign-out or to the
    next person at that computer, on every answer but the ones that are the
    same for everyone. An answer that said no-cache, a run's stream among
    them, is told no-store instead, since no-cache still lets a copy be
    kept. Answers made before the rest of the panel sees a request, a
    refusal of the address or of the sign-in, carry both too."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        anyones = path == _ANYONES or path.startswith(_ANYONES_UNDER)

        async def said(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                if not anyones and "no-store" not in (headers.get("cache-control") or "").lower():
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, said)


def _ubuntu_install_message() -> str:
    # The Ubuntu host replaces this with its check of the installed files.
    return ""


_UBUNTU_INSTALL_EVENTS = "/api/ubuntu/install"


class UbuntuInstallChanged:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        method, path = scope["method"], scope["path"]
        message = _ubuntu_install_message()
        if not message or (method, path) == ("GET", _UBUNTU_INSTALL_EVENTS):
            return await self.app(scope, receive, send)
        if (method, path) == ("GET", "/"):
            page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
                    '<meta name="viewport" content="width=device-width, initial-scale=1">'
                    f'<title>PaperPull</title><style>{PANEL_CSS}</style></head>'
                    '<body class="ubuntu-install-ended"><main id="ubuntu-install-ended" class="card pad">'
                    f'{html.escape(message)}</main></body></html>')
            response = HTMLResponse(page, headers={"Content-Security-Policy": _script_policy(page)})
        else:
            await _read_what_was_sent(receive)
            response = JSONResponse({"detail": message}, status_code=410)
        await response(scope, receive, send)


# Added after the server's sign-in gate, so these come first, the frame and
# privacy headers outermost of the panel's own, so that a refusal carries
# them too.
app.add_middleware(UbuntuInstallChanged)
app.add_middleware(OwnAddressOnly)
app.add_middleware(NotInAFrame)
app.add_middleware(KeptPrivate)


def _desktop_only() -> None:
    """Showing a file in this computer's file manager, or choosing the
    folder the downloaders are in, means nothing on PaperPull Server, whose
    documents are in the shared folder it was given."""
    if server_mode.enabled():
        raise HTTPException(404, "not on PaperPull Server")


def _not_in_sample() -> None:
    """Anything that changes an archive is refused while the panel is
    looking at the sample. Reading it and building spreadsheets from it are
    the point, so those are not guarded."""
    if _SAMPLE is not None:
        raise HTTPException(409, "This is the sample archive. "
                                 "Leave the sample first.")


# Before the terms of use are accepted the page asks for these alone, to draw
# itself behind the dialog and to offer the sample. Every other route of the
# API carries _terms_first (gui/tests/test_terms.py holds each to it).
BEFORE_THE_TERMS = {("POST", "/api/ubuntu/quit"), ("GET", _UBUNTU_INSTALL_EVENTS),
                    ("POST", "/api/terms"), ("POST", "/api/sample"), ("GET", "/api/apps"),
                    ("GET", "/api/accounts"), ("GET", "/api/providers")}
# I understand was pressed in this process, whether or not the answer could
# be saved. A page whose answer was not saved goes on (api_terms), and the
# terms are asked again the next time the panel's page opens.
_TERMS_TAKEN = False


def _terms_first() -> None:
    """A run or a sign-in, a folder shown, a file handed over, a spreadsheet
    built or a setting saved waits for the terms of use to be accepted,
    whatever the page shows. The sample is invented and every route that
    changes an archive is refused there (_not_in_sample), so while the panel
    is looking at it this lets everything through. The dialog alone kept
    these from the page until the sample could be opened before it, and a
    tab that still shows the sample after another left it, or after the
    panel started again, would act on the real folder."""
    if _SAMPLE is None and not _TERMS_TAKEN and terms_due():
        raise HTTPException(409, "Accept the Terms of Use first. Reload the page to read them.")


def _entry_script(app_dir: Path):
    for p in sorted(app_dir.glob("*.py")):
        if ENTRY_RE.match(p.name):
            return p
    return None


def _server_template_for(install_dir: Path):
    """On PaperPull Server, the one shipped template an install runs, or None.

    Provider code on the server comes from the image, never from the data
    folder. An install is tied to its template by its single entry-shaped
    script's name, the same signal refresh_installs matches on. This is fail
    closed. The install must hold exactly one entry-shaped script, and that
    name must be the entry script of exactly one template the image ships,
    or the install does not map and nothing is run for it. A renamed
    provider folder still resolves, since its entry script keeps its name. A
    second, added or renamed script, or a name no template ships, does not,
    so a writable data folder cannot steer the server onto an unintended
    provider's code.
    """
    root = _templates_root()
    if root is None:
        return None
    entries = [p for p in sorted(install_dir.glob("*.py")) if ENTRY_RE.match(p.name)]
    if len(entries) != 1:
        return None
    name = entries[0].name
    matches = [d for d in root.iterdir()
               if d.is_dir() and (d / name).is_file()
               and _entry_script(d) is not None and _entry_script(d).name == name]
    if len(matches) != 1:
        return None
    return matches[0]


def _venv_python(app_dir: Path):
    r"""The app's own interpreter, on either venv layout.

    Windows puts it in .venv\Scripts\python.exe; macOS and Linux use
    .venv/bin/python."""
    for rel in ("Scripts/python.exe", "bin/python", "bin/python3"):
        candidate = app_dir / ".venv" / rel
        if candidate.exists():
            return candidate
    return None


def _python_for(app_dir: Path) -> str:
    """The interpreter to run one app with.

    The app's own venv when it has one, otherwise this program's own. In
    the packaged build that is the single bundled interpreter, which
    carries the shared core and every app's dependencies. In a checkout it
    is gui/.venv, the one environment setup-all builds for every app
    (#65). Before setup-all has filled it, it holds the panel's packages
    and none of an app's, and an app run under it died on `No module
    named 'paperpull_core'`, a sentence about the wrong interpreter that
    tells a tester nothing. The run endpoint refuses that case before it
    gets here (setup_needed)."""
    if _ubuntu():
        return sys.executable
    venv = _venv_python(app_dir)
    return str(venv) if venv else sys.executable


# What every app imports. In a checkout the panel's own interpreter runs
# an app with no venv of its own, so it has to have these, which setup-all
# gives it. The shared core brings pypdf with it.
APP_NEEDS = ("paperpull_core", "playwright", "pypdf")

# {(interpreter, PYTHONPATH, when its packages folder last changed): answer}
_RUNS_APPS: dict = {}


def _packages_stamp():
    """When this interpreter's packages folder last changed, which every pip
    install and uninstall does, or None."""
    try:
        return Path(sysconfig.get_paths()["purelib"]).stat().st_mtime_ns
    except (OSError, KeyError):
        return None


def _runs_apps() -> bool:
    """Whether this program's own interpreter can run an app, asked of a
    new process of it, as a run starts one.

    Asking this process would be wrong both ways. The naming page puts the
    core on the panel's own path, which no run inherits, and a core that
    setup-all installs while the panel is open reaches only a process
    started after it. The answer is kept until the packages folder
    changes, so a page that lists every app starts one process, not one
    for each. The page's first list of apps asks it off the event loop,
    and a request on the loop that asks again waits at most the limit."""
    key = (sys.executable, os.environ.get("PYTHONPATH", ""), _packages_stamp())
    if key not in _RUNS_APPS:
        probe = ("import importlib.util as u, sys; "
                 "sys.exit(not all(map(u.find_spec, %r)))" % (list(APP_NEEDS),))
        try:
            ok = subprocess.run([sys.executable, "-c", probe], cwd=str(HERE),
                                stdin=subprocess.DEVNULL, capture_output=True,
                                timeout=30).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        _RUNS_APPS.clear()
        _RUNS_APPS[key] = ok
    return _RUNS_APPS[key]


def setup_needed(meta: dict) -> str:
    """Why this app cannot be run yet, or "".

    Only ever true in a checkout, apart from the sample archive. The
    packaged build has no venv anywhere and does not need one, and in a
    checkout an app with no venv of its own runs on the panel's, once
    setup-all has given it what an app needs."""
    if _SAMPLE is not None:
        return ("This is the sample archive, so there is nothing to sign in "
                "to and nothing to download.\n\n"
                "Everything already in it was invented to show what a real "
                "archive looks like. Accounts and both spreadsheets "
                "work on it exactly as they would on yours.\n\n"
                "To see the sign-in step, leave the sample, add a provider, "
                "open it and press Open sign-in window. Your own browser opens "
                "on that provider's sign-in page. Nothing is downloaded until "
                "you have signed in there yourself, and PaperPull never sees "
                "what you type.")
    if _is_packaged() or _venv_python(Path(meta["dir"])) is not None or _runs_apps():
        return ""
    script = "setup-all.command" if sys.platform != "win32" else "setup-all.bat"
    return ("This provider is not set up yet, so there is nothing to run "
            "it with.\n\n"
            "  1. Open  %s\n"
            "  2. Double-click  %s  and let it finish\n"
            "  3. Come back here and RELOAD this page\n\n"
            "setup-all sets up every provider at once, in one environment "
            "they all share, so it is needed only once." % (HERE.parent, script))


def _login_flag(script: Path) -> str:
    try:
        text = server_mode.read_text(script, errors="ignore")
    except Exception:
        text = ""
    return "--open-browser" if "--open-browser" in text else "--login"


def _is_example(cfg: Path) -> bool:
    """Whether a config beside a provider is its example, or a copy a sync
    service or Finder made of it, "config.example 2.json" from iCloud or
    "config.example copy.json", that nobody filled in. None of those is an
    account. The test is paperpull_core.ports.is_example, which Login's
    port check reads by too, so a copy somebody filled in is an account in
    both. Without the core only the example itself is passed over, and a
    copy is listed, since an account hidden is never run."""
    mod = _ports()
    try:
        if mod is not None:
            return bool(mod.is_example(cfg))
    except Exception:
        pass
    return cfg.name == "config.example.json"


def _accounts(app_dir: Path):
    accts = ["primary"]
    for cfg in sorted(app_dir.glob("config.*.json")):
        if _is_example(cfg):
            continue
        name = cfg.name[len("config."):-len(".json")]
        # Linux and macOS take a line break in a file name, and the panel
        # never makes such a config (_LABEL_RE), so one is not an account it
        # lists or runs. Its name would be on the command line each of its
        # runs shows, and in what the run prints. On the server /data may be
        # a shared folder others can write to.
        if not run_result.on_one_line(name):
            continue
        accts.append(name)
    return accts


def discover_apps():
    apps = {}
    if not apps_root().exists():
        return apps
    server = server_mode.enabled()
    for d in sorted(apps_root().iterdir()):
        # A provider folder whose name holds a line break, which Linux and
        # macOS allow, is not one the panel lists or runs, for the reason
        # _accounts gives.
        if not d.is_dir() or not run_result.on_one_line(d.name) or (_ubuntu() and d.is_symlink()):
            continue
        script = _entry_script(d)
        if not script:
            continue
        if server:
            # PaperPull Server runs the image's copy of the provider, found
            # by its full path, with the image's own interpreter. The data
            # folder decides none of this, so a file changed or planted in
            # /data cannot change which code or interpreter runs. The login
            # flag is read from the trusted template, not the /data script.
            # An install that does not map to exactly one shipped template
            # is listed but not runnable (_start_run refuses it), rather
            # than falling back to anything in /data.
            tmpl = _server_template_for(d)
            tmpl_entry = _entry_script(tmpl) if tmpl else None
            apps[d.name] = {
                "name": d.name,
                "dir": str(d),
                "script": str(tmpl_entry) if tmpl_entry else script.name,
                "script_name": (tmpl_entry.name if tmpl_entry else script.name),
                "template_dir": str(tmpl) if tmpl else None,
                "python": sys.executable,
                "login_flag": _login_flag(tmpl_entry) if tmpl_entry else "--login",
                "accounts": _accounts(d),
                # The server never uses a /data virtual environment and needs
                # no setup, so both read honestly here.
                "has_venv": False,
                "needs_setup": False,
                "runnable": tmpl is not None,
                "reviews_names": _reviews_names(tmpl_entry),
            }
            continue
        apps[d.name] = {
            "name": d.name,
            "dir": str(d),
            "script": script.name,
            "script_name": script.name,
            "template_dir": None,
            "python": _python_for(d),
            "login_flag": _login_flag(script),
            "accounts": _accounts(d),
            "has_venv": _venv_python(d) is not None,
            # Only a checkout is ever told to run setup, and only until
            # setup-all has given the panel's own interpreter what an app
            # needs. The packaged app has no per-app venv and needs none,
            # the interpreter it falls back to carries everything, and
            # nothing in the sample is ever run, so there it is advice
            # about a problem that cannot arise.
            "needs_setup": (_SAMPLE is None and _venv_python(d) is None
                            and not _is_packaged() and not _runs_apps()),
            "runnable": True,
            "reviews_names": _reviews_names(script),
        }
    return apps


def _reviews_names(script) -> bool:
    """Whether an app has Review Names, which every receipt app has and no
    document app does (core/tests/test_every_app_reviews_a_name_once.py
    counts them). On the server it is the image's own script that says."""
    return bool(script) and Path(script).name.endswith("_receipts.py")


@app.get("/api/apps", dependencies=[Depends(_same_origin_only)])
def api_apps():
    refreshed = refresh_installs()
    apps = discover_apps()
    return {"apps_root": str(apps_root()), "documents_root": _documents_root(), "root_source": root_source(),
            "fresh_checkout": fresh_checkout(), "actions": {k: v["label"] for k, v in ACTIONS.items()},
            "more_actions": list(MORE_ACTIONS), "redownload_actions": list(REDOWNLOAD_ACTIONS),
            # The runs that go on to their end when their page goes, which the
            # page offers no Stop for.
            "finished_when_left": list(FINISHED_WHEN_LEFT),
            "apps": apps, "refreshed": refreshed,
            # The name each provider folder goes by on the page, as the rows have it.
            "provider_names": {name: _provider_of(meta)[0] for name, meta in apps.items()},
            # What the server's header says about where new documents go, and
            # why this host cannot give Chrome its sandbox, if it cannot.
            "server": ({"paperless": server_mode.paperless_connected(),
                        "sandbox": server_mode.sandbox_problem()}
                       if server_mode.enabled() else None)}


# -- the panel's tools ---------------------------------------------------------
#
# The Status tab, both spreadsheets, the sample and Add a person each run a
# script from tools/, loaded by its path. In a checkout, in the desktop
# package and in the server image it sits in tools/ beside the panel's own
# folder (server/build.py and server/Dockerfile carry every one the panel
# names, and gui/tests/test_every_panel_tool_reaches_the_server.py fails on
# one they leave out). Older desktop layouts kept some of them beside the
# installs instead, and the desktop still looks there for those.
#
# PaperPull Server never does. There the apps root is the shared folder,
# which anybody who may write to the share can fill, and a script found
# there would run inside the container that holds every signed-in browser
# profile.

def _tool_places(name: str) -> tuple:
    """Where tools/<name> may be, in the order looked."""
    own = HERE.parent / "tools" / name
    if server_mode.enabled():
        return (own,)
    return (own, apps_root() / name, apps_root().parent / name, HERE.parent / name)


# -- how current each archive is ---------------------------------------------

def _status_module():
    """tools/status.py, imported from wherever this deployment keeps it.

    The control panel can be run from the repo or from the folder holding the
    installs, and the reporter does not sit in the same place relative to both.
    If it cannot be found the panel says so and everything else carries on,
    because a missing report is no reason to lose the buttons that actually
    download things.
    """
    global _STATUS_MOD
    if _STATUS_MOD is not None:
        return _STATUS_MOD or None
    import importlib.util
    for cand in _tool_places("status.py"):
        try:
            if not cand.is_file():
                continue
            spec = importlib.util.spec_from_file_location("paperpull_status", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _STATUS_MOD = mod
            return mod
        except Exception:
            continue
    _STATUS_MOD = False
    return None


def _export_module():
    """tools/export_purchases.py, found the same way as the status reporter."""
    global _EXPORT_MOD
    if _EXPORT_MOD is not None:
        return _EXPORT_MOD or None
    import importlib.util
    for cand in _tool_places("export_purchases.py"):
        try:
            if not cand.is_file():
                continue
            spec = importlib.util.spec_from_file_location("paperpull_export", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _EXPORT_MOD = mod
            return mod
        except Exception:
            continue
    _EXPORT_MOD = False
    return None


@app.post("/api/export", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
async def api_export(request: Request):
    """Every purchase from every receipt archive under the root, as one
    spreadsheet written beside the installs. Rebuilt from the apps' own
    order-history CSVs each time, so nothing here reads a PDF and the file
    is never the copy anyone edits."""
    global _LAST_EXPORT
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    as_csv = bool(body.get("csv"))
    provider = str(body.get("provider") or "").strip() or None
    mod = _export_module()
    if mod is None:
        return {"ok": False, "reason": "This copy of PaperPull is missing export_purchases.py. Download PaperPull again to repair it."}
    if provider:
        # Only a provider the exporter itself found may be named, so the page
        # cannot steer the filename or the folder walk.
        known = {p["provider"].lower(): p["provider"] for p in mod.providers(apps_root())}
        if provider.lower() not in known:
            return {"ok": False, "reason": f"No receipts saved for {provider} yet. Get new documents first."}
        provider = known[provider.lower()]
    try:
        result = mod.export(apps_root(), None, provider, as_csv)
    except (Exception, SystemExit) as e:
        # SystemExit too, the core's refusal of a link in the shared folder
        # (shared_folder.LeadsOut), which inside the panel would otherwise
        # end the panel itself.
        return {"ok": False, "reason": "The file was not made (%s). Try again." % (
            str(e).splitlines()[0][:120] if str(e) else type(e).__name__)}
    if not result["sources"]:
        return {"ok": False, "reason": "No receipts saved yet. Get new documents from a shop such as "
                "Amazon or Target first."}
    _LAST_EXPORT = Path(result["path"])
    return {"ok": True, **result}


@app.get("/api/export/providers", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_export_providers():
    """Which providers a spreadsheet makes sense for. Receipt archives have
    line items. Statement archives do not, and are left off the list rather
    than offered a button that would produce an empty file."""
    mod = _export_module()
    if mod is None:
        return {"available": False, "providers": []}
    try:
        return {"available": True, "providers": mod.providers(apps_root())}
    except Exception as e:
        return {"available": False, "providers": [], "reason": str(e).splitlines()[0][:120]}


def _transactions_tool() -> Optional[Path]:
    """tools/export_transactions.py, wherever this deployment keeps it. It
    runs as a subprocess rather than in-process, because reading hundreds
    of PDFs takes minutes and the page wants to watch it happen."""
    for cand in _tool_places("export_transactions.py"):
        if cand.is_file():
            return cand
    return None


@app.get("/api/export/transactions/providers", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_export_transactions_providers():
    """Statement archives with PDFs on disk, the ones a transactions
    workbook can be built from."""
    tool = _transactions_tool()
    if tool is None:
        return {"available": False, "providers": [], "reason": "This copy of PaperPull is missing export_transactions.py. Download PaperPull again to repair it."}
    try:
        return {"available": True, "providers": _transactions_module(tool).providers(apps_root())}
    except Exception as e:
        return {"available": False, "providers": [], "reason": str(e).splitlines()[0][:120]}


def _transactions_module(tool: Path):
    """The tool loaded in the panel, for what it can say without opening a
    PDF."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("paperpull_export_tx", tool)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@app.get("/api/export/transactions/accounts", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_export_transactions_accounts(provider: str = ""):
    """The accounts of one provider a transactions workbook can be made for
    (#404), by the names PaperPull shows them under. Why there are none
    when they could not be read, which the page says, since a file made
    then takes every account."""
    tool = _transactions_tool()
    if tool is None:
        return {"accounts": [], "reason": "This copy of PaperPull is missing export_transactions.py."}
    try:
        return {"accounts": _transactions_module(tool).provider_accounts(apps_root(), provider.strip())}
    except Exception as e:
        return {"accounts": [], "reason": "%s while reading the records" % type(e).__name__}


def _event(data="", name: Optional[str] = None) -> str:
    """One event of a stream the page reads, the only way one is written
    (gui/tests/test_stream_lines.py holds every stream to it).

    The stream is lines, and an empty line ends an event, so its data is
    written as one line whatever it holds. A line break in it, which a name
    from the disk can carry on Linux and macOS (a person's config, a folder
    the panel lives in, a provider folder in /data on the server), is
    written as \\n and so can never end the event early or start a line
    naming another (a result, a done)."""
    return (("event: %s\n" % run_result.one_line(name) if name else "")
            + "data: %s\n\n" % run_result.one_line(data))


@app.get("/api/export/transactions", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_export_transactions(provider: str = "", csv: str = "",
                            account: Annotated[Optional[List[str]], Query()] = None):
    """Build the transactions workbook, streaming the tool's progress the
    way a run streams. Only a provider the tool itself lists may be named,
    and only its accounts as listed (#404). With no account named, every
    one is taken. One that is no longer there is refused rather than left
    out, and so is an empty name, which would otherwise read as none."""
    tool = _transactions_tool()
    if tool is None:
        raise HTTPException(404, "This copy of PaperPull is missing export_transactions.py. Download PaperPull again to repair it.")
    provider = (provider or "").strip()
    if provider:
        known = {p["provider"].lower(): p["provider"]
                 for p in api_export_transactions_providers().get("providers", [])}
        if provider.lower() not in known:
            raise HTTPException(400, f"No statements saved for {provider} yet. Get new documents first.")
        provider = known[provider.lower()]
    accounts = list(dict.fromkeys(account or []))
    if accounts:
        if not provider:
            raise HTTPException(400, "Choose a provider before choosing its accounts.")
        listed = {a["account"] for a in api_export_transactions_accounts(provider)["accounts"]}
        if not listed.issuperset(accounts):
            raise HTTPException(400, "The accounts at %s have changed. Reload this page and choose again." % provider)
    cmd = [sys.executable, str(tool), "--root", str(apps_root())]
    if provider:
        cmd += ["--provider", provider]
    # One word each, so a name that starts with a dash is never an option.
    cmd += ["--account=" + a for a in accounts]
    if csv in ("1", "true", "yes"):
        cmd += ["--csv"]

    async def stream():
        global _LAST_EXPORT
        yield _event("$ export_transactions.py " + " ".join(cmd[3:]))
        # Checked and claimed with nothing awaited between, as a run is, so
        # Restart and update either waits for this spreadsheet or comes first
        # and it never starts (api_update_restart).
        if _UPDATE_RESTARTING:
            yield _event(_RESTARTING_SAYS)
            yield _event(1, "done")
            return
        # The version goes to the app so that a file it writes says which
        # build wrote it. Every failure file so far has carried an empty
        # version, which is the one field that says what a tester ran.
        # The mark is the one its line naming the spreadsheet carries, so
        # that only that line, never a provider's folder name it printed,
        # says which file Show and the server's download hand over.
        mark = run_result.new_mark()
        _BUILDING.add(mark)
        try:
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8",
                       PAPERPULL_VERSION=VERSION, **{run_result.MARK_ENV: mark})
            try:
                proc = _panel_child(cmd, cwd=str(tool.parent), stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding="utf-8", errors="replace", bufsize=1, env=env)
            except Exception as e:
                yield _event("[failed to start] %s" % e)
                yield _event(1, "done")
                return
            wrote, holds = None, []
            try:
                while True:
                    line = await to_thread.run_sync(proc.stdout.readline)
                    if not line:
                        break
                    said = run_result.exported(line.rstrip("\r\n"), mark)
                    if said is not None:
                        wrote, holds = said, run_result.export_holds(line.rstrip("\r\n"), mark)
                        continue
                    yield _event(line.rstrip())
                code = await to_thread.run_sync(proc.wait)
                # It writes only into the folder it was given, so a path
                # anywhere else is not its spreadsheet.
                if code == 0 and wrote and Path(wrote).resolve().parent == apps_root().resolve():
                    _LAST_EXPORT = Path(wrote)
                    yield _event(json.dumps({"path": wrote, "holds": holds}), "result")
                yield _event(code, "done")
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        if _ubuntu():
                            proc.wait()
                _ubuntu_child_done(proc)
                if proc.stdout:
                    proc.stdout.close()
        finally:
            _BUILDING.discard(mark)
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/export/reveal", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_desktop_only)])
def api_export_reveal():
    """Show the last spreadsheet this panel wrote in the file manager. Takes no
    path from the page on purpose, only the one the server itself wrote."""
    p = _LAST_EXPORT
    if not p or not p.is_file():
        raise HTTPException(404, "Create the file first.")
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(p)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p.parent)])
    except Exception as e:
        raise HTTPException(500, "Could not open the folder (%s)." % e)
    return {"ok": True}


@app.get("/api/export/download", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_export_download():
    """On PaperPull Server, the last spreadsheet this panel wrote, handed to
    the browser, where the desktop shows it in a folder. Like reveal, it
    takes no path from the page, only the one the panel itself wrote.

    That name is in the data folder, often a share others can write, and
    one of them could have put a link there since the export ended, to the
    server's settings in /config or a signed-in profile. So it is opened
    again now, as a file of its own inside the folder the export was given,
    and sent from that same open (_open_plain), where a file response
    opened it again by name and followed a link."""
    if not server_mode.enabled():
        raise HTTPException(404)
    p = _LAST_EXPORT
    if not p or not os.path.lexists(p):
        raise HTTPException(404, "Create the file first.")
    fd = _exported(p)
    if fd is None:
        raise HTTPException(404, "That spreadsheet has changed since PaperPull made it. "
                                 "Create it again.")
    fh = os.fdopen(fd, "rb")
    size = os.fstat(fd).st_size

    def chunks():
        # No more than it held when it was opened, the length the browser
        # is told, though a share writer could still be adding to it.
        left = size
        try:
            while left > 0:
                part = fh.read(min(1024 * 1024, left))
                if not part:
                    return
                left -= len(part)
                yield part
        finally:
            fh.close()
    kind = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    return StreamingResponse(chunks(), media_type=kind,
                             headers={**_attachment(p.name), "Content-Length": str(size)})


def _exported(p: Path):
    """An open handle on the spreadsheet at p, or None. Only a file of its
    own inside the folder both exports write into, the apps root, and on
    the server only when that folder is inside the data folder."""
    root = os.path.realpath(apps_root())
    if server_mode.enabled():
        data = os.path.realpath(server_mode.data_root())
        try:
            if os.path.commonpath([_same(root), _same(data)]) != _same(data):
                return None
        except ValueError:
            return None
    return _open_plain(p, root)


def _jsonable(value):
    """Dates arrive as date/datetime objects, which JSON cannot carry."""
    if isinstance(value, datetime):
        return value.isoformat(timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


@app.get("/api/status", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_status():
    """How current each archive is, and which periods look missing.

    Deliberately a plain def rather than async. The scan walks every install
    and reads each state file, which takes seconds across a full set, and a
    sync endpoint is handed to a worker thread instead of stalling the event
    loop while somebody is watching a download stream.
    """
    mod = _status_module()
    if mod is None:
        return {"available": False, "rows": [], "gaps": [],
                "reason": "This copy of PaperPull is missing tools/status.py. Download PaperPull again to repair it.",
                "root": str(apps_root())}
    try:
        rows = mod.scan_all(apps_root())
    except Exception as e:
        return {"available": False, "rows": [], "gaps": [],
                "reason": "PaperPull could not read how current each account is (%s)." % str(e).splitlines()[0][:120],
                "root": str(apps_root())}

    out, gaps = [], []
    for row in rows:
        try:
            grouped = [_jsonable(g) for g in mod.group_gaps(row.get("gaps") or [])]
        except Exception:
            grouped = []
        if grouped:
            gaps.append({"provider": row.get("provider") or row.get("folder"),
                         "windows": grouped})
        item = {k: _jsonable(v) for k, v in row.items() if k != "gaps"}
        item["label"] = mod.LABEL.get(row.get("status"), str(row.get("status")))
        item["cadence"] = mod._fmt_cadence(row.get("cadence_days"))
        out.append(item)
    return {"available": True, "root": str(apps_root()), "rows": out, "gaps": gaps}


# -- every account at a glance ---------------------------------------------------
#
# The home page answers "what needs me" with one row per provider and person.
# A row comes from three things, the status reporter run on that account's
# own folder, the panel's own record of the runs it started there, and
# whether one of them is running now. Nothing here says an account is signed
# in, since nothing short of a run can know that (a page with no sign-in
# challenge on it is not a session).

RUN_LOG = "panel-runs.json"
RUN_LOG_KEEP = 20
# (app name, account) -> {"action", "started"} for each run streaming now.
_RUNS: dict = {}
# The runs that download, whose ending decides whether an account was left
# partway. A Login, a Discover or a Verify that stops leaves nothing to
# continue, so it never makes a row say Continue.
DOWNLOAD_ACTIONS = ("pilot", "all", "resume")
# The runs that move documents to the documents folder.
MOVE_ACTIONS = ("move_documents", "move_documents_apply")
# The files a row lists as the newest it saved.
LATEST_SHOWN = 4


@app.get("/api/finishing", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_desktop_only)])
async def api_finishing():
    """What is applying its changes now and must not be stopped partway,
    named by its action alone. A Rename or a Move applying its changes
    (FINISHED_WHEN_LEFT), the Move into the documents folder that ends a
    download run (_move_new_documents), named as the Move it is, and a
    history import.

    PaperPull.app asks this when its window goes, and waits while it names
    anything before it stops the panel and every run the panel started
    (gui/mac_host.py). A Rename or a Move stopped partway would leave the
    index and progress.json naming files it had already moved. A run stays
    in _RUNS until it has finished and been noted, whether its page is still
    open or went and left it to finish by itself, so an empty list means
    nothing is left that a stop would break. It changes nothing and names
    no account. Only on the desktop, since PaperPull Server has no window
    to close."""
    names = ["move_documents_apply" if run.get("moving") else run.get("action")
             for run in list(_RUNS.values())
             if run.get("action") in FINISHED_WHEN_LEFT or run.get("moving")]
    if _IMPORTING.locked():
        names.append("history_import")
    return {"finishing": sorted(names)}


def _account_root(meta: dict, account: str) -> Path:
    """The folder an account's documents and records are written to."""
    return server_mode.output_root(Path(meta["dir"]), account)


def _read_run_log(root: Path) -> list:
    try:
        raw = json.loads(server_mode.read_text(root / RUN_LOG))
    except (OSError, ValueError):
        return []
    return [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []


def _note_run(root: Path, entry: dict) -> None:
    """Put a run's outcome first in its account's run log, keeping the
    newest RUN_LOG_KEEP. Best effort. A folder that cannot be written keeps
    no log, and a run is never failed for it."""
    path = root / RUN_LOG
    text = json.dumps(([entry] + _read_run_log(root))[:RUN_LOG_KEEP], indent=1)
    try:
        # A new file of its own, never one already there. On the server the
        # folder is in the shared folder, where a link left at a fixed name
        # would have this write land wherever it points. The swap below
        # replaces a link at the log's own name rather than follow it.
        tmp = root / ("%s.%s.tmp" % (RUN_LOG, os.urandom(6).hex()))
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                     0o666)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        return
    # On Windows a reader holding the log, OneDrive's sync, a virus scanner
    # or another tab reading the accounts, makes the swap fail for a moment.
    # A few short tries, since this can run on the panel's own thread when a
    # page goes away, then the leftover is cleared.
    for attempt in range(5):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
        except OSError:
            break
    try:
        tmp.unlink()
    except OSError:
        pass


def _saved_this_run(root: Path, started: float) -> list:
    """The names of the files a run saved, from the new-this-run.txt it
    wrote, for the page to list. A list older than the run is the last
    run's, left in place by a run that stopped before writing its own."""
    listed = root / "new-this-run.txt"
    try:
        if os.lstat(listed).st_mtime < started:
            return []
        # A plain file of its own, never a pipe, which held the panel's
        # thread for good, and on the server never read through a link.
        lines = server_mode.read_text(listed, errors="replace").splitlines()
    except (OSError, ValueError):
        return []
    names = []
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name = re.split(r"[\\/]", line)[-1]
        if name and name not in names:
            names.append(name)
    return names[:500]


def _latest_saved(root: Path) -> list:
    """The newest files an account saved, as {"name", "date"}, read from its
    own records. Names only, so nothing here ever names a path to open."""
    try:
        raw = json.loads(server_mode.read_text(root / "progress.json", "utf-8-sig"))
    except (OSError, ValueError):
        return []
    found = []
    for rec in raw.values() if isinstance(raw, dict) else ():
        if not isinstance(rec, dict):
            continue
        # A record from before an app wrote downloaded_ok has none at all,
        # and one it finished says Completed. Target's from before 0.41.1 are
        # that way, so its page said Nothing saved yet over 67 receipts. One
        # that says downloaded_ok false was not saved.
        ok = rec.get("downloaded_ok")
        if not (ok is True or (ok is None and rec.get("state") == "Completed")):
            continue
        name = rec.get("pdf_filename")
        if not isinstance(name, str) or not name.strip():
            continue
        when = rec.get("date") or rec.get("purchase_date") or ""
        found.append({"name": re.split(r"[\\/]", name)[-1],
                      "date": when if isinstance(when, str) else ""})
    found.sort(key=lambda f: f["date"], reverse=True)
    return found[:LATEST_SHOWN]


def _provider_of(meta: dict) -> tuple:
    """(provider name, kind) for an install, from its own storage.py, the
    way the welcome list reads a template."""
    try:
        src = server_mode.read_text(Path(meta["dir"]) / "storage.py", errors="ignore")
    except (OSError, ValueError):
        src = ""
    p, k = _PROVIDER_RE.search(src), _KIND_RE.search(src)
    name = meta["name"]
    for tail in (" Statements", " Receipts"):
        if name.endswith(tail):
            name = name[:-len(tail)]
    return (p.group(1) if p else name), (k.group(1) if k else "")


# The exit of a run that found no signed-in browser, core
# run_reporting.NOT_SIGNED_IN, which static/app.js keeps too.
NOT_SIGNED_IN = 7


def _last_outcome(entry) -> str:
    """How a logged run ended, in one word the page turns into a sentence.
    "" for a run that finished cleanly or no run at all."""
    if not entry:
        return ""
    if entry.get("closed"):
        return "closed"
    code = entry.get("exit_code")
    result = entry.get("result") if isinstance(entry.get("result"), dict) else None
    if code == 130:
        return "interrupted"
    # Found no signed-in browser, so nothing started and there is nothing
    # to continue (core run_reporting.NOT_SIGNED_IN).
    if code == NOT_SIGNED_IN:
        return "signin"
    if code not in (0, None):
        return "failed"
    if result and result.get("stopped"):
        # A Resume that stopped because no run read the list to its end,
        # which only Pilot or Run All carries on from. Continue would only
        # stop there again (#124).
        return "unlisted" if result.get("list_not_read") else "stopped"
    if result and result.get("attention"):
        return "attention"
    return ""


# The order the home page lists accounts in, most in need first.
STATE_ORDER = ("stopped", "signin", "attention", "unreadable", "overdue", "due", "gap",
               "never", "not_started", "nostatus", "unknown", "current", "ongoing")


def _account_state(row, outcome: str, gaps: list, known: bool = True) -> str:
    """One word for where an account stands. A run that did not finish
    comes first, since the next step is to continue it, or to read the list
    again after a Resume with nothing more to carry on with. Then what the last
    run left to look at, then how current the archive is, then gaps. An
    archive whose status could not be read is never called not started."""
    if outcome in ("closed", "interrupted", "failed", "stopped", "unlisted"):
        return "stopped"
    if outcome == "signin":
        return "signin"
    if outcome == "attention":
        return "attention"
    if row is None:
        return "not_started" if known else "nostatus"
    status = str(row.get("status") or "")
    if status in ("unreadable", "overdue", "due", "never"):
        return status
    if gaps:
        return "gap"
    return status if status in STATE_ORDER else "unknown"


# What in a run's result says it may not have read the provider's whole list
# or taken everything on it, so the gaps it left say nothing about whether a
# run could fill them. "part" is a run that read one of the account's lists
# and left another unopened, so it does not make the account current either.
_UNSETTLING = ("stopped", "list_not_read", "failed", "validation_failures",
               "manual_review", "wrong_document", "part")

# What a record says of a document with nothing left to take, beside
# downloaded_ok. Of the states the document apps write, Completed is a
# document taken, and No Longer Listed is one the provider's list, read
# whole, has stopped showing. Every other state they write is left. No Receipt
# Available is a download control not found, or Dominion's placeholder for a
# bill it keeps no PDF of, and a record set aside for review is not counted
# as saved by status.py, though a run does not ask for either again, so
# either may be what the gap is missing. gui/tests/test_accounts.py holds
# this to the states the apps write.
_NOTHING_TO_TAKE = ("Completed", "No Longer Listed")

# The apps whose list says in its log, in words of its own, that it saw a
# document and did not list it. What they leave out is in no record, so their
# records cannot say a run took everything, and a run of theirs settles no
# gap (_took_everything). Wells Fargo, AmFam and SBA pass over a control that
# would not answer and say the next run takes it, and one read two ways, for a
# person. American Express leaves out a year-end row that stays at a card
# switch, since whose it is cannot be told. Discover Bank passes over an
# account its menu holds with no usable id, and that run stops at its end, so
# it would settle nothing anyway. Chase leaves out a statement its page saves
# only through a menu, which it never presses. ING leaves a document its
# Postbox marks unread alone when include_unread is false, and comdirect every
# PostBox row that looks unread, since asking for it may mark it read. CHECK24
# leaves a contract whose page it does not know, and that run ends as one that
# did not read the whole list. The others pass
# over a row they cannot date or open.
# gui/tests/test_accounts.py finds these by a log line written out as one
# string. An app can also pass over a document and say so some other way, or
# leave no trace at all, as Citi does with a requested statement not ready yet
# and PayPal with a report still being made, which is why _settled waits for
# a second run on another day.
_LISTS_LEAVE_OUT = frozenset({"aafmaa", "affirm", "ally", "amex", "amfam", "aok", "applecard",
                              "att", "chase", "check24", "comdirect", "discoverbank", "dkb", "golden1",
                              "ibkr", "ing", "sba", "statefarm", "tsp", "wellsfargo"})


def _gap_keys(gaps) -> list:
    """Each gap status.py found, as one string per series and dates, sorted.
    What a whole run leaves is noted in these terms and compared in them. A
    JSON list, so no account or summary holding a separator can make one
    series' gap read as another's."""
    keys = set()
    for g in gaps or []:
        if isinstance(g, dict):
            keys.add(json.dumps([str(_jsonable(g.get(k)) or "")
                                 for k in ("account", "summary", "after", "before")]))
    return sorted(keys)


def _whole_clean_run(entry) -> bool:
    """A Run All with no dates set that finished on its own, with nothing
    stopped, failed or set aside. Only such a run can settle a gap, and only
    when it left nothing to take (_took_everything). A Pilot takes the newest
    few, a scoped run part of the history, and Download again is a restore."""
    if not isinstance(entry, dict) or entry.get("action") != "all":
        return False
    if entry.get("exit_code") != 0 or entry.get("closed") or entry.get("redownload"):
        return False
    if entry.get("scope"):
        return False
    result = entry.get("result")
    if not isinstance(result, dict):
        return False
    return not any(result.get(k) for k in _UNSETTLING)


def _day(entry) -> str:
    """The calendar day a run ended, or "" when its log entry does not say."""
    ended = str(entry.get("ended") or "")
    try:
        return date.fromisoformat(ended[:10]).isoformat()
    except ValueError:
        return ""


def _noted(entry) -> set:
    """The gaps a whole run's log entry noted as left, none when it noted none."""
    left = entry.get("gaps_left")
    return {str(k) for k in left} if isinstance(left, list) else set()


def _is_plain_file(path: Path) -> bool:
    """Whether a path is a regular entry itself, never a link, so a link
    never tells whether something it points at exists."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def _older_unread(root: Path) -> bool:
    """Whether the account's last-listing.json says its list was not read
    whole, for the page's notice about older years and nothing else. It never
    changes a run. The file is opened once, by the guarded reader, and read
    as core's listing reads a note (listing.last, _before): a note that says
    complete is False is a list not read whole, and a scoped listing that
    stopped says what the note said before it. With no note at all, the old
    mark a receipt app left is a list that stopped. A note that cannot be
    read, or that says nothing, is False."""
    try:
        note = _read_json(root / "last-listing.json")
        if isinstance(note, dict):
            if note.get("scoped") is True and note.get("complete") is False \
                    and note.get("before", "") in (True, False, None):
                return note.get("before") is False
            if isinstance(note.get("complete"), bool):
                return note["complete"] is False
        # A note that says nothing, or none: the mark an older version left
        # while a list was being read is a list that stopped, as core reads it.
        return _is_plain_file(root / ".discovery-unfinished")
    except Exception:
        return False


def _settled(state: str, gaps, log: list) -> bool:
    """Whether a gap row is one a run cannot fill (#149). It is when the
    newest whole, clean Run All noted every gap the row shows now as left
    after it had read the provider's list and left nothing to take, and an
    earlier one, ended on another day, noted each of them too. A run can
    leave a document its records do not show, a statement not ready yet, a
    year that did not answer, and the next run usually takes it, so one run
    alone settles nothing. Neither says anything of what the person's own
    settings kept a run from looking at. A newest whole run that noted no
    gaps, as one that left something notes none, settles nothing. A gap that
    appears afterwards, from a history put back, say, still counts, and a
    row that is due, stopped or anything but a gap is never settled, since a
    new document may be waiting there."""
    if state != "gap":
        return False
    now = _gap_keys(gaps)
    if not now:
        return False
    whole = [e for e in log if _whole_clean_run(e)]
    if not whole:
        return False
    day = _day(whole[0])
    if not day or not set(now) <= _noted(whole[0]):
        return False
    earlier = [_noted(e) for e in whole[1:] if _day(e) not in ("", day)]
    return all(any(key in noted for noted in earlier) for key in now)


def _settings_leave_out(row: dict, config: dict) -> bool:
    """Whether the person's own settings keep a listed document out of a run,
    by the two rules of every app's _in_scope that a Run All with no dates
    set is held to. A gap they leave out is their choice, and may settle.
    Only what the account's config file itself says counts here."""
    floor = config.get("default_start_date")
    if isinstance(floor, str) and str(row.get("date") or "") < floor:
        return True
    types = config.get("document_types")
    return isinstance(types, list) and bool(types) and row.get("category") not in types


def _nothing_left(root: Path, config: dict) -> bool:
    """Whether an account's own records say its last run left nothing to take.

    A run does not report what it leaves in one way. First Horizon, Bilt,
    Simmons and Alpaca leave a document whose Download is turned off with no
    record at all and finish clean, and the next run takes it. So the records
    are read. The list has to be noted as read to its end, and every document
    in discovery.json has to have a record in progress.json saying it is
    taken or gone, unless the person's own settings leave it out. Every app
    keeps these under one key (gui/tests/test_accounts.py), and a key that
    does not match reads as left. Records that cannot be read, or that say
    nothing was listed, answer False. A document the list passed over and
    never wrote to discovery.json cannot be seen here at all."""
    note = _read_json(root / "last-listing.json")
    if not isinstance(note, dict) or note.get("complete") is not True:
        return False
    listed = _read_json(root / "discovery.json")
    kept = _read_json(root / "progress.json")
    if not isinstance(listed, dict) or not listed or not isinstance(kept, dict):
        return False
    for key, row in listed.items():
        if not isinstance(row, dict):
            return False
        if _settings_leave_out(row, config):
            continue
        rec = kept.get(key)
        if not isinstance(rec, dict):
            return False
        if not (rec.get("downloaded_ok") or rec.get("state") in _NOTHING_TO_TAKE):
            return False
    return True


def _took_everything(meta: dict, account: str, root: Path, result) -> bool:
    """Whether a whole, clean run left nothing to take, as far as anything
    can tell. Documents a run counts as left unsaved, an app whose list can
    leave a document out, or records that do not show it all, answer False,
    and the run then settles no gap."""
    slug = str(meta.get("script_name") or "").rsplit("_", 1)[0]
    if slug in _LISTS_LEAVE_OUT or result.get("alike"):
        return False
    config = _read_json(Path(meta["dir"]) / ("config.json" if account == "primary"
                                             else "config.%s.json" % account))
    return _nothing_left(root, config if isinstance(config, dict) else {})


# The gaps a person has said cannot be filled, each by its own key
# (_gap_keys) with when, in the account's own folder (#283). An app whose
# list can leave a document out never settles a gap (_LISTS_LEAVE_OUT), and
# a statement a provider no longer offers is a gap no run fills, so only the
# person can say so. Only that series and stretch of dates stops counting,
# and a gap whose dates change is a new one.
ACCEPTED_GAPS_FILE = "panel-accepted-gaps.json"


def _accepted_gaps(root: Path) -> dict:
    """The gaps a person has accepted, each key with when. A note that
    cannot be read, or entries that are not a key and a time, are nothing
    accepted. On PaperPull Server a note that is a link is read as none, as
    the set-aside check's is (_checked_items)."""
    path = root / ACCEPTED_GAPS_FILE
    if not server_mode.own_file(path):
        return {}
    data = _read_json(path)
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str) and v}


def _split_gaps(gaps, accepted: dict):
    """status.py's gaps as (still open, accepted), each a list of the raw
    gaps."""
    still, taken = [], []
    for g in gaps or []:
        keys = _gap_keys([g])
        (taken if keys and keys[0] in accepted else still).append(g)
    return still, taken


def _series_label(gap: dict) -> str:
    """A gap's series as the page names it, the way status.py's group_gaps
    labels each member of a window."""
    acct, summary = str(gap.get("account") or ""), str(gap.get("summary") or "")
    return summary if (not acct or acct in summary) else (acct + " " + summary).strip()


def _grouped_gaps(mod, gaps) -> list:
    """Gaps grouped by window as the page shows them, each with its series,
    every one by its own key and label. A window several series share is
    what a run that failed part way looks like, so the page accepts each
    series on its own and never a whole window at once."""
    try:
        grouped = [_jsonable(g) for g in mod.group_gaps(gaps)]
    except Exception:
        return []
    for g in grouped:
        members = [raw for raw in gaps
                   if [str(_jsonable(raw.get(k))) for k in ("after", "before")]
                   == [str(g.get("after")), str(g.get("before"))]
                   and raw.get("missing") == g.get("missing")]
        series = {}
        for raw in members:
            keys = _gap_keys([raw])
            if keys:
                series[keys[0]] = _series_label(raw)
        g["keys"] = sorted(series)
        g["series"] = [{"key": k, "label": series[k]} for k in sorted(series, key=lambda k: (series[k], k))]
    return grouped


def _gap_series_of(mod, meta: dict) -> tuple:
    """The categories an app says come as a regular series (AppSpec
    gap_series), read from its code, never from an account's records folder,
    which for a second person or an output_dir of its own holds no
    storage.py (#277). On PaperPull Server from the shipped template only,
    never /data, where a storage.py planted in the shared folder could quiet
    every gap. () when it cannot be read, which makes every category a
    series, as before."""
    if server_mode.enabled():
        code = meta.get("template_dir")
    else:
        code = meta.get("dir")
    reader = getattr(mod, "_gap_series", None)
    if not code or reader is None:
        return ()
    try:
        return tuple(reader(Path(code)))
    except Exception:
        return ()


def _gaps_left(root: Path, meta: Optional[dict] = None) -> list:
    """The gaps an account's archive shows now, for a whole run's log entry.
    `meta`, the app's, says where its code is (_gap_series_of)."""
    mod = _status_module()
    if mod is None:
        return None
    row = (mod.scan_install(root) if meta is None
           else mod.scan_install(root, series=_gap_series_of(mod, meta)))
    return _gap_keys((row or {}).get("gaps"))


# How long an account stays off the list once it has been checked: as long
# as its provider usually takes to send something, within these bounds.
QUIET_DAYS = (3, 14)
DONE_FILE = "panel-done.json"


def _checked_by(entry) -> bool:
    """Whether a logged run read the provider's whole list and finished, a
    Get new with every date and nothing stopped, failed or set aside
    (_whole_clean_run). A Continue reads no list of its own, so it is no
    check, as the card's "checked" never counts one (#148)."""
    return _whole_clean_run(entry)


def _when(text):
    """A time a record keeps, as this computer's clock reads it, or None. One
    written with its offset, by hand say, is taken to this computer's time,
    since it could not be compared with one written without."""
    try:
        when = datetime.fromisoformat(str(text))
        return when.astimezone().replace(tzinfo=None) if when.tzinfo is not None else when
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _done_at(root: Path) -> str:
    """When this account was last marked done, or ""."""
    data = _read_json(root / DONE_FILE)
    value = data.get("done_at") if isinstance(data, dict) else ""
    return value if isinstance(value, str) else ""


def _quieted(state: str, last, done_at: str, cadence, now=None, gaps=()) -> dict:
    """What a check, or Mark as done, does to an account's place on the list.
    "Due" is worked out from the age of the newest document, and a run that
    finds nothing new leaves that age alone, so an account just checked
    stayed due until its provider sent something. Marked done, it is off the
    list until a run after that, or the time runs out. Checked by a whole
    clean run, a due account is up to date for that time. A gap is left to
    _settled, since one run saying it could not fill a gap proves little,
    and a due account with gaps, which _account_state calls due first, is
    shown as the gap it still has rather than up to date."""
    now = now or datetime.now()
    days = max(QUIET_DAYS[0], min(QUIET_DAYS[1], cadence if isinstance(cadence, (int, float)) else QUIET_DAYS[1]))
    within = lambda when: when is not None and timedelta(0) <= now - when < timedelta(days=days)  # noqa: E731
    marked = _when(done_at)
    ended = _when((last or {}).get("ended")) if isinstance(last, dict) else None
    if state not in ("unreadable", "never", "not_started", "nostatus") and within(marked) \
            and (ended is None or marked > ended):
        return {"state": "current", "marked_done": done_at, "checked_quiet": ""}
    if state in ("due", "overdue") and _checked_by(last) and within(ended):
        if gaps:
            return {"state": "gap", "marked_done": "", "checked_quiet": ""}
        return {"state": "current", "marked_done": "", "checked_quiet": last["ended"]}
    return {"state": state, "marked_done": "", "checked_quiet": ""}


# What a run set aside for a person to check, read from the account's records,
# so one with no file to show is still named. The Manual Review folder alone
# says nothing of a document that could not be captured at all.
TO_CHECK_STATE = "Needs Manual Review"
CHECKED_FILE = "panel-checked.json"
OPENS_FROM_THE_PANEL = (".pdf", ".png", ".jpg", ".jpeg")
# What a run left that a person's look at the documents does not answer.
# Documents alike are never a reason to look (run_result.SAID_ONLY), so they
# are no reason to keep one either.
NOT_ANSWERED_BY_CHECKING = ("failed", "wrong_document")
# The counts of what a run set aside, each of which the records it wrote in
# that state have to cover before Needs a look goes. Target, Walmart and
# Meijer count a document that failed its check in validation_failures with
# no record in that state, an invoice put aside in Manual Review while its
# order's record stays saved, say.
SET_ASIDE_COUNTS = ("manual_review", "validation_failures")


def _checked_items(root: Path) -> dict:
    """The set-aside records a person has said are checked, each id with
    when. On PaperPull Server a note that is a link is read as none, since
    what was read through it would be written back into the shared folder."""
    path = root / CHECKED_FILE
    if not server_mode.own_file(path):
        return {}
    data = _read_json(path)
    return data if isinstance(data, dict) else {}


def _still_checked(when, record: dict) -> str:
    """When a person said a set-aside record was checked, or "" when they
    have not, or when a run has written the record since (updated_at), so a
    document set aside again by a later run is looked at again."""
    said, since = _when(when), _when(record.get("updated_at"))
    if said is None or (since is not None and since > said):
        return ""
    return str(when)


def _named_inside(path: Path, root: Path) -> bool:
    """Whether a path's own words put it inside root, judged before the
    disk is asked, so a record naming a share on another computer is never
    reached for."""
    try:
        here, home = _same(str(path)), _same(str(root))
        return os.path.commonpath([here, home]) == home
    except ValueError:
        return False


def _set_aside_file(root: Path, record: dict, kept_out=(), base=None):
    """The file a set-aside record names, or None. Only a plain document
    inside the account's own folder and in none of `kept_out`, another
    person's folder or a browser profile a config put inside it
    (_not_for_documents), since a record can have come from another
    computer. There its full path means nothing, so the file's name is
    looked for in Manual Review too. A path a run wrote as relative is read
    from the install's own folder, `base`, where every run starts."""
    raw, named = str(record.get("pdf_path") or ""), str(record.get("pdf_filename") or "")
    tries = [Path(raw) if Path(raw).is_absolute() else (base or root) / raw] if raw else []
    tries += [root / "Manual Review" / Path(n).name for n in (raw, named) if n]
    # A folder that holds this account's own, the first person's install
    # folder around a second person's say, keeps nothing out of it.
    kept_out = [other for other in kept_out if not _within(root, other)]
    for path in tries:
        if not _named_inside(path, root):
            continue
        # A file in a folder the panel may not search raises from is_file()
        # on Python 3.12 (a bug hunt of 2026-11-14), so it is asked here too.
        try:
            inside = path.resolve(strict=True).is_relative_to(root.resolve())
            plain = path.is_file() and not path.is_symlink()
        except (OSError, RuntimeError, ValueError):
            continue
        if (inside and plain
                and path.suffix.lower() in OPENS_FROM_THE_PANEL
                and not any(_within(path, other) for other in kept_out)):
            return path
    return None


def _to_check(root: Path, meta: dict, account: str) -> list:
    """What this account has set aside, newest first, for its page to list.
    A receipt's record names it by its summary and purchase date."""
    records = _read_json(root / "progress.json")
    if not isinstance(records, dict):
        return []
    aside = {key: rec for key, rec in records.items()
             if isinstance(rec, dict) and rec.get("state") == TO_CHECK_STATE}
    if not aside:
        return []
    checked, kept_out, base = _checked_items(root), _not_for_documents(meta, account), Path(meta["dir"])
    items = [{"id": key,
              "label": str(rec.get("title") or rec.get("summary") or rec.get("category")
                           or rec.get("document_type") or "Document"),
              "date": str(rec.get("date") or rec.get("purchase_date") or ""),
              "why": str(rec.get("notes") or ""),
              "file": _set_aside_file(root, rec, kept_out, base) is not None,
              "saved": bool(rec.get("pdf_path")),
              "set_aside_at": str(rec.get("updated_at") or ""),
              "checked": _still_checked(checked.get(key), rec)}
             for key, rec in aside.items()]
    return sorted(items, key=lambda item: item["date"], reverse=True)


def _all_checked(last, items: list) -> bool:
    """Whether a person has been through all that the last run left them.
    Never when any count of SET_ASIDE_COUNTS is more than the records the
    run wrote in that state, since the rest have no record to list, a card
    or a plan left unread (American Express, NetBenefits), a receipt that
    never showed (core not_shown) or an invoice that failed its check
    (Target). Nor when it left what checking does not answer."""
    result = last.get("result") if isinstance(last, dict) else None
    if not (items and isinstance(result, dict) and all(item["checked"] for item in items)):
        return False
    if any(result.get(k) for k in NOT_ANSWERED_BY_CHECKING):
        return False
    started, counts = _when(last.get("started")), [result.get(k) for k in SET_ASIDE_COUNTS]
    if started is None or any(type(count) is not int for count in counts):
        return False
    at = [_when(item["set_aside_at"]) for item in items]
    this_run = sum(1 for when in at if when is not None and when >= started)
    return all(count <= this_run for count in counts)


def _owner_of(meta: dict, account: str) -> str:
    """The account holder's name as the account's config gives it, or ""."""
    config = Path(meta["dir"]) / ("config.json" if account == "primary"
                                  else "config.%s.json" % account)
    try:
        owner = json.loads(server_mode.read_text(config, "utf-8-sig")).get("owner")
    except (OSError, ValueError, AttributeError):
        return ""
    return owner.strip()[:80] if isinstance(owner, str) else ""


def _account_row(mod, cards: dict, name: str, meta: dict, provider: str, kind: str,
                 slug: str, account: str) -> dict:
    """One provider and person, with where they stand."""
    root = _account_root(meta, account)
    row, known = None, mod is not None
    if mod is not None:
        try:
            row = mod.scan_install(root, series=_gap_series_of(mod, meta))
        except Exception:
            row, known = None, False
    gaps, accepted, open_gaps = [], [], []
    if row is not None:
        raw = [g for g in row.get("gaps") or [] if isinstance(g, dict)]
        open_gaps, taken = _split_gaps(raw, _accepted_gaps(root))
        gaps, accepted = _grouped_gaps(mod, open_gaps), _grouped_gaps(mod, taken)
    log = _read_run_log(root)
    last = next((e for e in log if e.get("action") in DOWNLOAD_ACTIONS), None)
    outcome = _last_outcome(last)
    to_check = _to_check(root, meta, account) if outcome == "attention" else []
    if _all_checked(last, to_check):
        outcome = ""
    running = _RUNS.get((name, account))
    state = _account_state(row, outcome, gaps, known)
    quiet = _quieted(state, last, _done_at(root), (row or {}).get("cadence_days"), gaps=gaps)
    return {
        "app": name, "account": account, "provider": provider,
        "store": _store_of(meta, account),
        "owner": _owner_of(meta, account),
        # The name its issues use, chase or amex, which a problem report
        # is filed under (static/app.js reportLink).
        "slug": _issue_slug(slug, cards),
        "gets": cards.get(slug, {}).get("documents", ""),
        "group": cards.get(slug, {}).get("group", ""),
        # A first shell downloads nothing yet, so the page never offers it
        # Get new or Continue, and its step after a sign-in is Record steps.
        "shell": cards.get(slug, {}).get("shell") is True,
        "kind": (row or {}).get("kind") or kind,
        "state": quiet["state"],
        "marked_done": quiet["marked_done"],
        "checked_quiet": quiet["checked_quiet"],
        "to_check": to_check,
        # A gap a whole, clean run could not fill, left out of "may have
        # something new" on the home page (#149).
        "settled": _settled(quiet["state"], open_gaps, log),
        # The listing note says the list was not read whole. For the notice
        # about older years only, never for what a run does.
        "older_unread": _older_unread(root),
        "documents": (row or {}).get("documents") or 0,
        "newest": _jsonable((row or {}).get("newest")),
        # When the app last read the provider's whole list, from the note
        # it keeps, so a run from a terminal counts as a check too, and a
        # Resume, a Verify or a Rename, which read no list, does not (#148).
        "checked": _jsonable((row or {}).get("last_listed")),
        # When the app last finished a run at all, from its own run summary,
        # for a run from a terminal, which the panel's log never sees.
        "ran": _jsonable((row or {}).get("last_run")),
        "age_days": (row or {}).get("age_days"),
        "cadence_days": (row or {}).get("cadence_days"),
        "cadence": mod._fmt_cadence((row or {}).get("cadence_days")) if mod else "-",
        "gaps": gaps,
        # Gaps the person said cannot be filled, which count for nothing
        # and are listed only so they can be taken back (#283).
        "accepted_gaps": accepted,
        "last_run": last, "last_outcome": outcome,
        "runs": log[:5],
        "latest": _latest_saved(root),
        "running": dict(running) if running else None,
        "runnable": meta.get("runnable", True),
        "needs_setup": meta.get("needs_setup", False),
    }


# -- two accounts on one debugging port ------------------------------------------
#
# A sign-in on a port a browser already holds joins that browser, so two
# accounts whose configs name one port sign in to one browser, one profile.
# A second person was given their app's port plus 10, moved past only the
# ports in use then, so an app set up after them could come with that port.
# One added now takes a port from 9400 up, but the people added before keep
# theirs. The account's row and page say so, from paperpull_core.ports,
# which Login asks too, so the two never disagree. Nothing is stopped for it.

_PORTS = None


def _ports():
    """paperpull_core.ports, from the core the panel ships beside, or None,
    in which case no row says a port is shared and nothing else changes."""
    global _PORTS
    if _PORTS is None:
        core = HERE.parent / "core"
        if (core / "paperpull_core" / "ports.py").is_file() and str(core) not in sys.path:
            sys.path.insert(0, str(core))
        try:
            from paperpull_core import ports as mod
            _PORTS = mod
        except Exception:
            _PORTS = False
    return _PORTS or None


def _shared_ports() -> dict:
    """Every account's config under the root whose port another one names
    (ports.findings), read once for all the rows, or {}. The providers this
    copy ships are passed too, so a moved account is never told the port of
    one set up later, as Login is never told it."""
    mod = _ports()
    try:
        if mod is None:
            return {}
        templates = _templates_root()
        shipped = ([templates] if templates else []) + mod.shipped_folders()
        return mod.findings(mod.installs_in(apps_root()), shipped)
    except Exception:
        return {}


def _and(items: list) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _port_note(shared: dict, meta: dict, account: str):
    """What an account's row and page say when another account beside it
    names its debugging port, or None. Every name and address in it is one
    line of text (ports.one_line), so a config with a stray character in it
    cannot keep the page from reading its rows."""
    mod = _ports()
    if not shared or mod is None:
        return None
    config = _account_config(meta, account)
    found = shared.get(mod.key_of(config))
    if found is None:
        return None
    names = [mod.who(n) for n in found.others]
    named = _and(names)

    def change(n, to):
        where = "%s in the %s folder" % (mod.one_line(n.config.name),
                                         mod.one_line(n.config.parent.name))
        if mod.key_of(n.config) == mod.key_of(config):
            return "in this account's config, %s, to %s" % (where, mod.one_line(to))
        return "in %s to %s" % (where, mod.one_line(to))
    what = "change cdp_url " + _and([change(n, to) for n, to in found.moves])
    return {
        "port": found.port,
        "with": names,
        "say": ("%s %s the same browser as this account, on port %d, so a run of any of "
                "them reads whichever account that browser is signed in to. To keep them "
                "apart, %s, %s no other account here names and no provider uses by "
                "default. Nothing is stopped for this."
                % (named[:1].upper() + named[1:], "signs in with" if len(names) == 1 else "sign in with",
                   found.port, what, "a port" if len(found.moves) == 1 else "ports")),
        "short": ("Signs in with the same browser as %s, on port %d. Open it to see how to "
                  "keep them apart."
                  % (named if len(names) == 1 else "%d other accounts" % len(names), found.port)),
    }


def _issue_slug(slug: str, cards: dict) -> str:
    """The name a problem report about this provider is filed under, which
    the page puts in a link to GitHub (static/app.js reportLink), or "".
    Only a provider PaperPull ships, one providers.json names, has one. The
    slug is read from the entry script's name in the person's own folder,
    and a script named by hand could carry any words, so a name that is not
    on that list never goes into a link."""
    return slug if isinstance(cards, dict) and slug in cards else ""


def account_rows() -> list:
    """Every provider and person, with where each stands. One account that
    cannot be read, a config written by hand say, gets a row that says so
    and never takes the others' rows down with it."""
    mod = _status_module()
    cards = _provider_notes()
    shared = _shared_ports()
    rows = []
    for name, meta in discover_apps().items():
        provider, kind = _provider_of(meta)
        # The template an install came from is named for its entry script,
        # chase_docs.py for apps/chase, which is how its line is found.
        slug = str(meta.get("script_name") or "").rsplit("_", 1)[0]
        for account in meta["accounts"]:
            try:
                row = _account_row(mod, cards, name, meta, provider, kind, slug, account)
            except Exception:
                running = _RUNS.get((name, account))
                row = {
                    "app": name, "account": account, "provider": provider, "owner": "",
                    "slug": _issue_slug(slug, cards),
                    "gets": cards.get(slug, {}).get("documents", ""),
                    "group": cards.get(slug, {}).get("group", ""),
                    "shell": cards.get(slug, {}).get("shell") is True, "kind": kind,
                    "state": "nostatus", "settled": False, "older_unread": False, "documents": 0, "newest": None,
                    "checked": None, "ran": None,
                    "age_days": None, "cadence_days": None, "cadence": "-", "gaps": [], "accepted_gaps": [],
                    "to_check": [],
                    "last_run": None, "last_outcome": "", "runs": [], "latest": [],
                    "running": dict(running) if running else None,
                    "runnable": meta.get("runnable", True),
                    "needs_setup": meta.get("needs_setup", False)}
            try:
                row["shared_port"] = _port_note(shared, meta, account)
            except Exception:
                row["shared_port"] = None
            rows.append(row)
    order = {s: i for i, s in enumerate(STATE_ORDER)}
    rows.sort(key=lambda r: (order.get(r["state"], len(order)), -(r["age_days"] or 0),
                             r["provider"].lower(), r["account"] != "primary", r["account"]))
    return rows


@app.get("/api/accounts", dependencies=[Depends(_same_origin_only)])
def api_accounts():
    """The home page's rows. A plain def, so the folder walk runs in a
    worker thread and a download streaming meanwhile is not held up."""
    return {"root": str(apps_root()), "root_source": root_source(),
            "status_available": _status_module() is not None,
            "accounts": account_rows()}


# The folders of an account's own that hold its records and never a
# document of the kind a person opens (core spec.INFRASTRUCTURE_FOLDERS).
# Manual Review holds a document, but one that failed its check, and is
# no place to be sent to find what was saved.
NOT_DOCUMENTS = frozenset({"Manual Review", "Logs", "Diagnostics", "Backups"})


def _documents_in_use(meta: dict, account: str, root: Path) -> str:
    """The documents folder an account's runs move its documents to, or ""
    when they stay in its own folder. Core takes documents_dir only when it
    is a full path that is no browser profile, holds no profile, does not
    hold the account's own folder and is not in its records
    (storage.set_documents_dir), and keeps documents in the account's own
    folder otherwise, so a value it would not use names no folder here
    either. A path that is not full would otherwise be read from wherever
    the panel was started."""
    raw = _documents_of(meta, account).strip()
    if not raw or not run_result.on_one_line(raw) or not Path(raw).is_absolute():
        return ""
    docs = Path(os.path.normpath(raw))
    profile = _config_of(meta, account).get("profile_dir")
    if isinstance(profile, str) and profile.strip():
        held = Path(server_mode.with_home(profile.strip()))
        held = held if held.is_absolute() else Path(meta["dir"]) / held
        # Each folder beside it a fallback or a named brand opens on too,
        # as the run refuses them (#222).
        if any(_within(docs, each) or _within(each, docs) for each in _with_brand_folders(held)):
            return ""
    if _within(root, docs) and not _within(docs, root):
        return ""
    if _within(docs, root):
        try:
            first = docs.resolve().relative_to(root.resolve()).parts[:1]
        except (ValueError, OSError, RuntimeError):
            first = ()
        if first and (first[0].lower() in {f.lower() for f in KEPT_FOLDERS} or first[0].startswith(".")):
            return ""
    return str(docs)


def _not_for_documents(meta: dict, account: str) -> list:
    """The folders inside an install or a person's folder that are never
    where their documents are, each account's browser profile, signed in,
    and each other account's own folder, which a config can put inside
    this one's."""
    out = []
    install = Path(meta["dir"])
    for other in meta.get("accounts", ()):
        profile = _config_of(meta, other).get("profile_dir")
        if isinstance(profile, str) and profile.strip():
            path = Path(server_mode.with_home(profile.strip()))
            out.extend(_with_brand_folders(path if path.is_absolute() else install / path))
        if other != account:
            try:
                out.append(_account_root(meta, other))
            except (ValueError, OSError):
                continue
    return out


def _document_folders(base: Path, kept_out: list) -> list:
    """The folders directly in base that can hold its documents, in name
    order, never a link, a record folder, a hidden one or one that is or
    holds a folder in kept_out."""
    try:
        children = sorted(base.iterdir())
    except OSError:
        return []
    return [c for c in children if c.is_dir() and not c.is_symlink()
            and c.name not in NOT_DOCUMENTS and not c.name.startswith((".", "_"))
            and not any(_within(other, c) for other in kept_out)]


def _where_documents_are(meta: dict, account: str) -> Path:
    """The folder to show for an account's documents. Its own folder holds
    its program and records beside them, and once a documents folder is
    set only what is saved from then on goes there, so it is the folder
    holding the newest PDF: the documents folder itself when that is where
    it is, or the folder of its own that holds it, Statements, say. With
    no PDF yet, the documents folder when set, or its own folder. Never a
    browser profile or another person's folder (_not_for_documents)."""
    root = _account_root(meta, account)
    docs = _documents_in_use(meta, account, root)
    bases = ([Path(docs)] if docs and Path(docs).is_dir() else []) + [root]
    kept_out = _not_for_documents(meta, account)
    newest = None
    for base in bases:
        children = _document_folders(base, kept_out)
        for child in children:
            try:
                # In name order, so of two saved the same second the
                # same one is shown on every computer.
                for f in sorted(child.rglob("*")):
                    if f.suffix.lower() == ".pdf" and f.is_file():
                        when = f.stat().st_mtime
                        if newest is None or when > newest[0]:
                            newest = (when, base, child)
            except OSError:
                continue
    if newest is None:
        return bases[0]
    _, base, child = newest
    return base if base is not root else child


def _saved_folder(meta: dict, account: str) -> str:
    """Where the documents an account's last download run saved are now,
    for its page to say "Saved to" it, or "" when that is more than one
    place or cannot be told. Read from the new-this-run.txt the run wrote,
    each file where it saved it, in a folder of its kind in the account's
    own folder, or at the same place in the documents folder once the panel
    moved it there (_move_new_documents). It is that folder of its kind
    when they are all in one, the account's own folder when they are in
    several of its own, and the documents folder when they were moved. The
    newest PDF would name the folder of an older document of another kind,
    and one folder of two a run saved in. Only the files the run's own log
    entry names are taken, and only in a folder of documents of this
    account, so a list left from an earlier run, or a line naming any other
    place, is not."""
    root = _account_root(meta, account)
    last = next(iter(_read_run_log(root)), None)
    if not last or last.get("action") not in DOWNLOAD_ACTIONS:
        return ""
    names = {n for n in (last.get("saved") or ()) if isinstance(n, str)}
    if not names:
        return ""
    try:
        lines = server_mode.read_text(root / "new-this-run.txt", errors="replace").splitlines()
    except (OSError, ValueError):
        return ""
    docs = _documents_in_use(meta, account, root)
    kinds = {c.name: c for c in _document_folders(root, _not_for_documents(meta, account))}
    try:
        home = root.resolve()
    except (OSError, RuntimeError):
        return ""
    places = set()
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or re.split(r"[\\/]", line)[-1] not in names:
            continue
        saved = Path(line)
        saved = saved if saved.is_absolute() else Path(meta["dir"]) / saved
        try:
            parts = saved.resolve().relative_to(home).parts
        except (ValueError, OSError, RuntimeError):
            continue
        if len(parts) < 2 or parts[0] not in kinds:
            continue
        if saved.is_file():
            places.add(kinds[parts[0]])
        elif docs and Path(docs).joinpath(*parts).is_file():
            places.add(Path(docs))
    if len(places) == 1:
        return str(places.pop())
    if places and places <= set(kinds.values()):
        return str(root)
    return ""


# What Open folder can be asked to show, each a folder the panel works out
# itself: the documents, where a run's documents are, a run's support file
# or recording, what a run set aside, or the account's own folder with its
# records.
REVEAL_FOLDERS = {"diagnostics": "Diagnostics", "aside": "Manual Review"}
# What the page says when that folder is not there, or is a link to
# somewhere else, and nothing opens.
REVEAL_MISSING = {
    "diagnostics": "This account has no Diagnostics folder of its own, so there is no support file to show. "
                   "Make a support report, and its file goes there.",
    "aside": "This account has no Manual Review folder of its own now, so there is nothing set aside to show. "
             "It may have been moved or emptied since the run.",
}


def _documents_folder_or_404(meta: dict, account: str, what: str = "documents") -> Path:
    try:
        if what == "documents":
            folder = _where_documents_are(meta, account)
        elif what == "saved":
            saved = _saved_folder(meta, account)
            if not saved:
                raise HTTPException(404, "Where the last run's documents are cannot be told now. "
                                         "Open folder on the account's page shows its documents.")
            folder = Path(saved)
        else:
            folder = _account_root(meta, account)
            # A button named for Manual Review or Diagnostics opens that
            # folder or nothing, never the account's own folder in its place.
            if what in REVEAL_FOLDERS:
                inner = folder / REVEAL_FOLDERS[what]
                if inner.is_symlink() or not inner.is_dir():
                    raise HTTPException(404, REVEAL_MISSING[what])
                folder = inner
    except ValueError:
        raise HTTPException(404, "PaperPull cannot find this account's folder. Check its config.json, "
                                 "or remove the provider and add it again.")
    if not folder.is_dir():
        raise HTTPException(404, "That folder does not exist yet.")
    return folder


@app.get("/api/saved-in", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_desktop_only)])
def api_saved_in(app: str = "", account: str = "primary"):
    """Where an account's last download run saved its documents
    (_saved_folder), for the page to say "Saved to" it beside an Open folder
    that shows the same folder, or "" when that cannot be told and the page
    says nothing. Takes the app's name and the account, both checked
    against what the panel itself found, and never a path. A plain def, so
    the reading runs in a worker thread."""
    apps = discover_apps()
    if app not in apps or account not in apps[app]["accounts"]:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    try:
        folder = _saved_folder(apps[app], account)
    except ValueError:
        folder = ""
    return {"folder": folder if folder and Path(folder).is_dir() else ""}


@app.post("/api/reveal", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_desktop_only)])
async def api_reveal(request: Request):
    """Show where one account's documents are in the file manager
    (_where_documents_are). Takes the app's name and the account, both
    checked against what the panel itself found, and never a path."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    name = str((body or {}).get("app") or "")
    account = str((body or {}).get("account") or "primary")
    what = str((body or {}).get("what") or "documents")
    if what not in ("documents", "saved", "records", *REVEAL_FOLDERS):
        raise HTTPException(400, "unknown folder to show")
    apps = discover_apps()
    if name not in apps or account not in apps[name]["accounts"]:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    # The walk for the newest PDF reads the disk, so it runs in a worker
    # thread and a download streaming meanwhile is not held up.
    folder = await run_in_threadpool(_documents_folder_or_404, apps[name], account, what)
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", str(folder)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])
    except Exception as e:
        raise HTTPException(500, "Could not open the folder (%s)." % e)
    return {"ok": True}



@app.post("/api/sample", dependencies=[Depends(_same_origin_only)])
async def api_sample(request: Request):
    """Look at the sample archive, or stop looking at it.

    Takes {"on": true} or {"on": false}. Turning it on copies the shipped
    sample somewhere writable the first time and points the panel there.
    Turning it off puts the panel back on whatever root it had, which was
    never changed, because this is a mode and not a setting.
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    # Off the event loop, since a browser save holds what this waits for.
    return await to_thread.run_sync(_set_sample, (body or {}).get("on", True))


def _set_sample(on) -> dict:
    """The sample archive on or off. It changes the folder the panel is on as
    a change of apps folder does, so it is made under the lock a browser save
    holds, after the marks that name no folder are tagged with the one being
    left."""
    global _SAMPLE, _STATUS_MOD, _EXPORT_MOD
    with _BROWSER_SETTINGS:
        try:
            _migrate_legacy_marks(_marks_root(), strict=True)
        except OSError as e:
            raise HTTPException(500, "Could not change the folder (%s). Try again." % e)
        _SAMPLE = _open_sample() if on else None
        _STATUS_MOD = None      # both are looked for relative to the root
        _EXPORT_MOD = None
        return {"sample": _SAMPLE is not None, "root": str(apps_root()),
                "apps": _looks_like_installs(apps_root())}


def _root_problem(raw: str):
    """The folder a person typed for their PaperPull folder, and "", or None
    and what is wrong with it, in words to show under the field. A folder
    that does not exist yet is fine, since setting up makes it, as long as
    the nearest one above it that does can be written to."""
    raw = str(raw or "").strip().strip('"')
    if not raw:
        return None, "Paste the folder path first."
    root = Path(raw).expanduser()
    if _ubuntu() and root != apps_root():
        return None, "This edition has its own provider folder. Use Import history to bring records over."
    if not root.is_absolute():
        return None, "Give the full path, starting from the drive (C:\\) or from /."
    if root.exists() and not root.is_dir():
        return None, "That is a file, not a folder. Choose a folder."
    if _in_fresh_checkout_apps(root):
        return None, CHECKOUT_APPS
    above = root
    while not above.exists() and above.parent != above:
        above = above.parent
    if not above.is_dir() or not _can_make_a_folder_in(above):
        return None, "PaperPull cannot write there. Choose a folder you can write to, such as one in Documents."
    return root, ""


# Whether os.access says yes to every folder asked whether it can be written,
# as it does on Windows (_can_make_a_folder_in).
_ACCESS_SAYS_YES_TO_FOLDERS = sys.platform == "win32"


def _can_make_a_folder_in(folder: Path) -> bool:
    """Whether a folder can be made inside `folder`, which is what setting
    up does there. os.access answers that on macOS and Linux. On Windows it
    reads only the read-only flag, which says nothing of a folder's own
    rights, so it says yes to every folder, Program Files too, and there
    Windows itself is asked (_windows_may_add_a_folder). Nothing is written
    either way, since the welcome's check changes nothing."""
    if not os.access(folder, os.W_OK):
        return False
    if not _ACCESS_SAYS_YES_TO_FOLDERS:
        return True
    return _windows_may_add_a_folder(folder)


def _windows_may_add_a_folder(folder: Path) -> bool:
    """Whether Windows lets this person add a folder inside `folder`. The
    folder is opened asking for that one right, FILE_ADD_SUBDIRECTORY, so
    Windows checks it against the folder's own rights and nothing on disk
    changes. It is that right and not the right to add a file, since a
    person may make a folder at the top of C:\\ and not a file. Anything
    that cannot be asked says yes, and Set up then says what went wrong."""
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel32.CreateFileW
        create.restype = wintypes.HANDLE
        create.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    except (ImportError, AttributeError, OSError):
        return True
    add_subdirectory, share_all, open_existing, backup_semantics = 0x0004, 0x0007, 3, 0x02000000
    handle = create(str(folder), add_subdirectory, share_all, None, open_existing,
                    backup_semantics, None)
    if handle is None or handle == ctypes.c_void_p(-1).value:
        return False
    kernel32.CloseHandle(handle)
    return True


# The folders a sync service keeps in step with its cloud, by the name of
# a folder on the way. A PaperPull folder holds each provider's signed-in
# browser profile, which the terms say anyone holding it can act as you
# with, so one inside these is warned of, never refused. A name that starts
# a service's own folder name, "OneDrive - Contoso" or "Dropbox (Personal)",
# is matched by its start. "My Drive" and "Mobile Documents" are ordinary
# words too, so only a folder of exactly that name counts, and "My Drivers"
# is not warned of.
_SYNCED = (("icloud", "iCloud Drive"), ("onedrive", "OneDrive"), ("dropbox", "Dropbox"),
           ("googledrive", "Google Drive"), ("google drive", "Google Drive"))
_SYNCED_EXACTLY = {"mobile documents": "iCloud Drive", "my drive": "Google Drive"}


def _synced_by(root: Path) -> str:
    """The sync service a folder sits inside, by name, or ""."""
    for part in root.parts:
        low = part.lower()
        if low in _SYNCED_EXACTLY:
            return _SYNCED_EXACTLY[low]
        for start, name in _SYNCED:
            if low.startswith(start):
                return name
    return ""


@app.post("/api/root/check", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_desktop_only)])
async def api_root_check(request: Request):
    """What the welcome says of the folder typed in its first step, before
    the person goes on. That is what is wrong with it, the providers already
    set up in it, so they can open those instead of choosing again, and the
    sync service it sits inside. Changes nothing."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    # A folder on a network share that is offline answers only when the
    # share gives up, so the check runs in a worker thread, and every other
    # tab's requests are answered meanwhile.
    return await run_in_threadpool(_root_check, (body or {}).get("root"))


def _root_check(raw) -> dict:
    """What /api/root/check answers of a typed folder, read from the disk."""
    root, problem = _root_problem(raw)
    if problem:
        return {"ok": False, "problem": problem}
    found = []
    if root.is_dir():
        try:
            found = [d.name for d in sorted(root.iterdir()) if d.is_dir() and run_result.on_one_line(d.name)
                     and _entry_script(d)]
        except OSError:
            found = []
    return {"ok": True, "root": str(root), "found": found[:6], "found_count": len(found),
            "synced_by": _synced_by(root)}


@app.get("/api/root", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_root_get():
    root = apps_root()
    return {"root": str(root), "exists": root.is_dir(),
            "apps": _looks_like_installs(root), "source": root_source(),
            "settings_file": str(_settings_path())}


@app.post("/api/root", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_desktop_only),
                                     Depends(_not_in_sample)])
async def api_root_set(request: Request):
    """Remember where the downloaders live.

    Takes a folder path typed into the page. It must exist and it must be a
    folder, and the response says how many apps were found there so the
    person can tell at once whether they pointed at the right place. It does
    not refuse an empty folder outright, because pointing at a folder before
    moving the installs into it is a reasonable order of operations.
    """
    if _ubuntu():
        raise HTTPException(409, "This edition has its own provider folder. Use Import history to bring records over.")
    if os.environ.get("APPS_ROOT"):
        raise HTTPException(409, "PaperPull was started with APPS_ROOT set, so "
                                 "the folder cannot be changed here. Start it "
                                 "without APPS_ROOT to change it.")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    raw = str((body or {}).get("root") or "").strip().strip('"')
    if not raw:
        raise HTTPException(400, "Paste the folder path first.")
    root = Path(raw).expanduser()
    if not root.is_absolute():
        raise HTTPException(400, "Give the full path, starting from the drive "
                                 "(C:\\) or from /.")
    if not root.is_dir():
        raise HTTPException(400, "That folder does not exist. Check the path, or create the folder first.")
    if _in_fresh_checkout_apps(root):
        raise HTTPException(400, CHECKOUT_APPS)
    try:
        # Off the event loop, since a browser save holds what this waits for.
        await to_thread.run_sync(_set_apps_root, root)
    except OSError as e:
        raise HTTPException(500, "Could not save the folder (%s). Try again." % e)
    global _STATUS_MOD, _EXPORT_MOD
    _STATUS_MOD = None      # the status report is looked for relative to root
    _EXPORT_MOD = None      # and so is the exporter
    return {"root": str(root.resolve()), "exists": True,
            "apps": _looks_like_installs(root), "source": "settings",
            "settings_file": str(_settings_path())}


# -- setting up from nothing --------------------------------------------------
#
# A brand-new user has nothing to point at. Asking them where their
# downloaders are is a question they cannot answer, and the first version of
# this panel asked exactly that. What they need is to choose a folder, tick
# the providers they hold accounts with, and have the installs made for them
# from the templates the package already ships.

# Either quote, and a double-quoted name may hold an apostrophe. The first
# version stopped at any quote, which read provider="Lowe's" as "Lowe".
_PROVIDER_RE = re.compile(r"""provider\s*=\s*["']((?<=")[^"]+(?=")|(?<=')[^']+(?='))""")
_KIND_RE = re.compile(r"kind\s*=\s*(DOCUMENT|RECEIPT)")

# Never copied into a new install. A template in a repo checkout can have all
# of these sitting beside the code.
_TEMPLATE_SKIP = {".venv", "__pycache__", ".pytest_cache", "tests", "Backups",
                  "Logs", "Diagnostics", "Manual Review", "config.json",
                  "progress.json", "discovery.json"}

_PERSONAL_RUNTIME_FILES = ("config.json", "progress.json", "discovery.json",
                           "last-listing.json", "account-names.json",
                           "resume-turns.json",
                           "panel-runs.json", "plans.json",
                           "new-this-run.txt", "run-summary.txt",
                           # ING's home account, remembered per install (#169).
                           "ing-accounts.json",
                           # Scalable Capital's transactions already read (#170).
                           "scalable-transactions.json",
                           # The panel's own notes in an account folder, each
                           # naming the account's documents or gaps.
                           ACCEPTED_GAPS_FILE, CHECKED_FILE, DONE_FILE,
                           "documents-folders.json", "documents-folders-flat.json",
                           "documents-filed-flat.json")


# The rows a ledger open in another program could not take, kept beside it
# under its own name with this ending (core storage WAITING_ENDING). They are
# that account's rows, so they never travel to another install, and a copy
# in a template would be written into the ledger of every install made.
WAITING_ENDING = " (rows waiting).json"


def _is_someones_own(name: str) -> bool:
    """A file that belongs to whoever set that folder up, not to the code.

    A checkout used as the template root can hold an account's config,
    document index, run history and backups beside the code. None should
    travel to another install. The example config is the one that ships.
    """
    low = name.lower()
    if low == "config.example.json":
        return False
    return (any(low == item or low.startswith(item + ".") for item in _PERSONAL_RUNTIME_FILES)
            or (low.startswith("config.") and low.endswith(".json"))
            or low.endswith((".pdf", ".zip", ".csv", ".log", ".json.bak",
                             ".json.orig", ".csv.bak", WAITING_ENDING)))


def _skip_template_part(name: str) -> bool:
    return (name in _TEMPLATE_SKIP or _is_someones_own(name)
            or "browser-profile" in name.lower())


def _templates_root() -> Path | None:
    """Where the shipped app code lives. templates/apps in a package, apps/ in
    a checkout. None when neither exists."""
    for cand in (HERE.parent / "templates" / "apps", HERE.parent / "apps"):
        if cand.is_dir() and any(_entry_script(d) for d in cand.iterdir() if d.is_dir()):
            return cand
    return None


def _is_packaged() -> bool:
    """True inside the built package (templates/apps and no apps/ checkout).
    A checkout has Python and per-app venvs, the package has neither."""
    return ((HERE.parent / "templates" / "apps").is_dir()
            and not (HERE.parent / "apps").is_dir())


LAUNCHER_SUFFIXES = (".bat", ".command")

# The double-click files that also run in a folder the packaged app made,
# which has no venv, because they look for the app's own Python when the
# folder has no setup file (see tools/make_unix_launchers.py). review_names
# asks for one name at a time, so it cannot run in the panel. The rest call
# a venv the package never makes, or a system Python it cannot assume.
PACKAGED_LAUNCHERS = {"review_names.bat", "review_names.command"}


def _launcher_left_out(item: Path) -> bool:
    """Whether a template file is a double-click file this install could
    not run. A checkout install gets every one, a packaged install only
    those that find the app's own Python."""
    return (item.suffix.lower() in LAUNCHER_SUFFIXES and _is_packaged()
            and item.name.lower() not in PACKAGED_LAUNCHERS)


PROVIDER_CARDS = HERE / "providers.json"


def _provider_notes() -> dict:
    """What each app downloads, in a line written for the person choosing
    providers, keyed by slug, from providers.json beside this file.

    The welcome list used to show the "What it downloads" column of
    PROVIDERS.md, which is written for GitHub and carries who tested an app,
    issue numbers and how it reads the site, so a new user picking their
    bank read "Confirmed by @watling777 ... (#26)". providers.json holds the
    short line, the group the provider sits in, whether it has been run
    on a real account yet, and whether it is a first shell, which opens the
    site for a sign-in and downloads nothing yet (its site's NOT_MAPPED,
    core/tests/test_signin_watch.py holds the two equal). Best effort. A
    missing or broken file just means no note, never another document's
    text, and no provider called a shell."""
    try:
        data = json.loads(PROVIDER_CARDS.read_text(encoding="utf-8"))
        groups, cards = data["groups"], data["providers"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    notes = {}
    for slug, card in cards.items() if isinstance(cards, dict) else ():
        if not isinstance(card, dict):
            continue
        group = card.get("group", "")
        notes[slug] = {"documents": card.get("gets", ""),
                       "group": group,
                       "category": groups.get(group, "") if isinstance(groups, dict) else "",
                       "tested": card.get("tested", True) is not False,
                       "shell": card.get("shell") is True,
                       "note": card.get("note", "")}
    return notes


def install_folder_name(provider: str, kind: str) -> str:
    """"Chase Statements", "Amazon Receipts". The same convention the existing
    installs use, so a folder made here sits naturally beside one made by
    hand."""
    return "%s %s" % (provider, "Receipts" if kind == "RECEIPT" else "Statements")


_COUNTRIES = None


def _countries():
    """paperpull_core.countries, from the core the panel ships beside, or
    None, in which case no provider says a country, Amazon is set up on its
    default store as before, and nothing else changes."""
    global _COUNTRIES
    if _COUNTRIES is None:
        core = HERE.parent / "core"
        if (core / "paperpull_core" / "countries.py").is_file() and str(core) not in sys.path:
            sys.path.insert(0, str(core))
        try:
            from paperpull_core import countries as mod
            _COUNTRIES = mod
        except Exception:
            _COUNTRIES = False
    return _COUNTRIES or None


def _where(template: Path, src: str) -> dict:
    """A template's countries and stores, read from its storage.py source
    without running it, as countries.declared reads them. A store app's
    default store is the one its example config names, the store a run
    reads when the setting is left out."""
    mod = _countries()
    if mod is None:
        return {"countries": [], "country_names": [], "country_label": "",
                "may_work_elsewhere": False, "stores": [], "store_setting": "",
                "store_default": ""}
    d = mod.declared(src)
    out = mod.offered(d["countries"], d["may_work_elsewhere"])
    stores, setting = d["stores"], d["store_setting"] or ""
    default = ""
    if stores and setting:
        try:
            example = json.loads((template / "config.example.json").read_text(encoding="utf-8-sig"))
            default = example.get(setting) if isinstance(example, dict) else ""
        except (OSError, ValueError):
            default = ""
        if default not in stores:
            default = next(iter(stores))
    out.update({"stores": [{"site": s, "country": c, "name": mod.store_label(s, c)}
                           for s, c in stores.items()] if setting else [],
                "store_setting": setting if stores else "", "store_default": default})
    return out


def store_folder(info: dict, store: str) -> str:
    """"Amazon Receipts" for the default store, the name an install has
    always had, and "Amazon Receipts (amazon.de)" for any other, so a second
    store is an install of its own beside the first."""
    if not info.get("stores") or not store or store == info.get("store_default"):
        return info["folder"]
    return "%s (%s)" % (info["folder"], store)


def list_providers() -> list:
    """Every provider an install can be made for, with what it downloads,
    which countries it is for, and the stores of one with a store per
    country."""
    root = _templates_root()
    if root is None:
        return []
    notes = _provider_notes()
    out = []
    for d in sorted(root.iterdir()):
        if not d.is_dir() or not _entry_script(d):
            continue
        try:
            src = (d / "storage.py").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            src = ""
        p = _PROVIDER_RE.search(src)
        k = _KIND_RE.search(src)
        provider = p.group(1) if p else d.name
        kind = k.group(1) if k else "DOCUMENT"
        n = notes.get(d.name, {})
        item = {"slug": d.name, "provider": provider, "kind": kind,
                "folder": install_folder_name(provider, kind),
                "documents": n.get("documents", ""),
                "category": n.get("category", ""),
                "group": n.get("group", ""),
                "tested": n.get("tested", True),
                "note": n.get("note", "")}
        item.update(_where(d, src))
        out.append(item)
    return out


_STORE_PROVIDERS = None


def _store_providers() -> dict:
    """The providers with a store per country, by their entry script's name,
    which an install shares with its template. Read once, since the
    templates are PaperPull's own and do not change while it runs."""
    global _STORE_PROVIDERS
    root = _templates_root()
    if _STORE_PROVIDERS is None or _STORE_PROVIDERS[0] != str(root):
        found = {}
        for info in list_providers():
            script = _entry_script(root / info["slug"]) if root else None
            if info.get("stores") and script:
                found[script.name] = info
        _STORE_PROVIDERS = (str(root), found)
    return _STORE_PROVIDERS[1]


def _store_of(meta: dict, account: str) -> str:
    """The store an account of a provider with a store per country reads,
    such as amazon.de, the default one when its config names none, and ""
    for every other provider or a store that is not one."""
    info = _store_providers().get(meta.get("script_name"))
    if not info:
        return ""
    return _store_named(info, _config_of(meta, account).get(info["store_setting"]))


def _store_named(info: dict, value) -> str:
    """The store a config's setting names, read as the app reads it, so
    "www.amazon.de" is amazon.de, the default store when it names none, and
    "" for a store the provider does not have."""
    mod = _countries()
    store = mod.store_site(value) if mod else (value if isinstance(value, str) else "")
    store = store or info["store_default"]
    return store if store in {s["site"] for s in info["stores"]} else ""


def _stores_in(root: Path, info: dict) -> dict:
    """{store: folder name} for the installs of a store provider in root,
    each read from its own config, the first person's, as a run reads it.
    A store set by hand in a folder of any name counts."""
    found: dict = {}
    script = _entry_script(_templates_root() / info["slug"]) if _templates_root() else None
    if not script or not root.is_dir():
        return found
    for d in sorted(root.iterdir()):
        own = _entry_script(d) if d.is_dir() else None
        if own is None or own.name != script.name:
            continue
        cfg = _read_json(d / "config.json")
        store = _store_named(info, cfg.get(info["store_setting"]) if isinstance(cfg, dict) else None)
        if store:
            found.setdefault(store, d.name)
    return found


def _folder_for_store(root: Path, info: dict, store: str) -> str:
    """The folder a new install of this store gets, store_folder's name,
    unless a folder of that name is there and reads another store, set by
    hand in a folder of the old name, when the store goes beside the name,
    "Amazon Receipts (amazon.com)"."""
    name = store_folder(info, store)
    if store and os.path.lexists(root / name):
        theirs = _folder_store(root / name, info)
        if theirs and theirs != store:
            return "%s (%s)" % (info["folder"], store)
    return name


def _folder_store(folder: Path, info: dict) -> str:
    """The store an install folder's own config reads, the default one when
    it names none, "" when it cannot be read or names a store the provider
    does not have."""
    cfg = _read_json(folder / "config.json")
    return _store_named(info, cfg.get(info["store_setting"]) if isinstance(cfg, dict) else None)


def _stores_set_up(info: dict, apps: dict) -> list:
    """The stores a store provider already has an install or a person for,
    read from each account's own config, since a store can be set by hand
    in a folder of any name. An account that names no store reads the
    default one."""
    if not info.get("stores"):
        return []
    found = set()
    for meta in apps.values():
        if _store_providers().get(meta.get("script_name"), {}).get("slug") != info["slug"]:
            continue
        for account in meta.get("accounts") or []:
            store = _store_of(meta, account)
            if store:
                found.add(store)
    return sorted(found)


def _made_already(config: Path) -> bool:
    """Whether a config is there that is a file of its own, so one made
    meanwhile is never written over. A link left in its place, or on the
    server a second name of another file, is not one, and is replaced."""
    return os.path.exists(config) and server_mode.own_file(config)


# Held for the whole of one install being made, from looking for its folder
# to the end of its clean-up, so two requests for one provider never copy the
# template into one folder together, and one's clean-up never takes away
# what the other has copied. Taken before _BROWSER_SETTINGS, never after.
_INSTALLING = threading.Lock()
# The configs of installs made and not yet published with their folder, each
# with the browser it was given, so a retry after the folder could not be
# saved still gives them the browser Settings holds by then. Only for this
# run of the panel: a config left by an earlier one is taken for the
# person's, and left alone.
_UNPUBLISHED: dict = {}


def _config_key(config) -> str:
    """A config's place in _UNPUBLISHED, the file's own identity (device and
    index), so any spelling of it is the same config, a link, a hard link or
    another case on a volume that ignores case. Its resolved path with the
    case folded where it cannot be read."""
    try:
        st = os.stat(config)
        if st.st_ino:
            return "id:%d:%d" % (st.st_dev, st.st_ino)
    except OSError:
        pass
    return os.path.normcase(os.path.realpath(config))


def _hand_off(made, config: Path) -> None:
    """An install an earlier try made and never published is still the new
    install it was, so this try's publishing pass gives it the browser
    Settings holds by then."""
    first = _UNPUBLISHED.get(_config_key(config))
    if made is not None and first is not None:
        made.append((config, first))


def create_install(root: Path, slug: str, owner: str = "", store: str = "", made=None) -> str:
    with _INSTALLING:
        return _create_install_now(root, slug, owner, store, made)


def _create_install_now(root: Path, slug: str, owner: str = "", store: str = "",
                        made=None) -> str:
    """Make one install from its template. Returns "created" or "exists".
    Never overwrites, because an existing folder may hold years of history.
    For a provider with a store per country, `store` is the one it reads,
    its default store when none is given, and a store it does not have is
    refused, as the app itself refuses one."""
    tmpl_root = _templates_root()
    if tmpl_root is None:
        raise HTTPException(500, "This copy of PaperPull has no providers to set up. Download it again from paperpull.net.")
    src = tmpl_root / slug
    if not src.is_dir() or not _entry_script(src):
        raise HTTPException(400, "PaperPull has no provider called %r. Reload the page." % slug)
    info = next(p for p in list_providers() if p["slug"] == slug)
    if info.get("stores"):
        mod = _countries()
        asked = mod.store_site(store) if mod else store
        store = asked or info["store_default"]
        if store not in {s["site"] for s in info["stores"]}:
            raise HTTPException(400, "%s has no store called %r. Reload the page."
                                     % (info["provider"], str(store)[:60]))
        # A store an install here already reads is set up, whatever its
        # folder is called, and a second install of it would download every
        # order again into an empty history.
        held = _stores_in(root, info).get(store)
        if held:
            _hand_off(made, root / held / "config.json")
            return "exists"
        dst = root / _folder_for_store(root, info, store)
        # A folder of this store's name that reads another store is not
        # this store set up, and saying it was would offer it again forever.
        theirs = _folder_store(dst, info) if os.path.lexists(dst) else ""
        if theirs and theirs != store:
            raise HTTPException(409, "A folder named %s is already in %s and reads %s, so %s's %s "
                                     "store was not set up. Rename that folder, or point its "
                                     "config.json at %s, then try again."
                                     % (dst.name, root, theirs, info["provider"], store, store))
    else:
        store = ""
        dst = root / info["folder"]
    if os.path.lexists(dst):
        # One an earlier try made and never published is still the new
        # install it was, so this try gives it the browser Settings holds by
        # then, as it would have then. One the person has made or changed
        # since is left as it is, by the guards the publishing pass keeps.
        _hand_off(made, dst / "config.json")
        return "exists"
    # Most double-click launchers call .venv\Scripts\python.exe, which the
    # packaged app never has, and setup.bat wants a system Python it cannot
    # assume. Copied into a packaged install they are a folder of files that
    # all fail, right where a new user goes looking. The panel does their
    # job. review_names finds the app's own Python, so it goes in
    # (_launcher_left_out).
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        # A checkout used as a template can hold a signed-in profile and
        # personal runtime files beside its source.
        if any(_skip_template_part(part) for part in rel.parts):
            continue
        if _launcher_left_out(item):
            continue
        # On the server each folder is held inside the data folder and each
        # file written as a new one of its own (_make_folder, _copy_file),
        # since someone on the share can leave a link in a folder just made.
        if item.is_dir():
            _make_folder(dst / rel)
        else:
            _make_folder((dst / rel).parent)
            _copy_file(item, dst / rel)
    example = src / "config.example.json"
    if example.is_file():
        # The example IS the config for a fresh install. Its output_dir and
        # profile_dir are relative to the install folder. Its port is no
        # other app's example port, but it can still be a second person's.
        # Copied from PaperPull's own example, never the one just copied
        # into the shared folder, which a link could have replaced (a
        # private report of 2026-11-10).
        # Only this step holds the lock a browser save keeps, so the config
        # is made before that save lists the accounts or after it has chosen.
        with _BROWSER_SETTINGS:
            # Asked again here, since another request can have made this
            # config since the folder was looked at, and it is never
            # written over.
            if _made_already(dst / "config.json"):
                return "exists"
            _copy_file(example, dst / "config.json")
            _set_free_port(dst / "config.json")
            if not _browser_for_new(dst / "config.json"):
                shutil.rmtree(dst, ignore_errors=True)
                # Said as a store that could not be saved is, when the folder
                # cannot be taken away whole.
                left = (" Its folder %s could not be taken away whole, so delete it before "
                        "trying again." % dst if os.path.lexists(dst)
                        else " Nothing was left in %s. Try again." % root)
                raise HTTPException(500, "%s could not be set up, since its browser could not be "
                                         "saved in its config.json.%s" % (info["provider"], left))
            if made is not None:
                # With the browser it was just given, so a later pass only
                # touches one that still holds it.
                first = _browser_global(_read_settings())
                made.append((dst / "config.json", first))
                _UNPUBLISHED[_config_key(dst / "config.json")] = first
    if owner:
        _set_owner(dst / "config.json", owner)
    # The store goes in whatever else happens, since an install that read
    # another store than the one its folder names would file one country's
    # orders as another's.
    # The folder this call made goes again when it cannot be, so a second
    # try sets it up whole rather than finding it there reading the default
    # store.
    if store and not _set_setting(dst / "config.json", info["store_setting"], store):
        shutil.rmtree(dst, ignore_errors=True)
        # Windows leaves a file another program holds, and the folder with it.
        left = (" Its folder %s could not be taken away whole, so delete it before trying again."
                % dst if os.path.lexists(dst) else " Nothing was left in %s. Try again." % root)
        raise HTTPException(500, "%s could not be set up, since its store could not be saved in "
                                 "its config.json.%s" % (info["provider"], left))
    if server_mode.enabled():
        _set_profile(dst / "config.json", server_mode.profile_for(dst.name))
    return "created"


def _set_setting(config: Path, key: str, value: str) -> bool:
    """One setting written into a new install's config, as _set_owner
    writes the owner. False when it could not be."""
    if not server_mode.own_file(config):
        return False
    try:
        with _CONFIG_WRITES:
            data = json.loads(server_mode.read_text(config, "utf-8-sig"))
            if not isinstance(data, dict):
                return False
            data[key] = value
            _write_text(config, json.dumps(data, indent=2))
    except (OSError, ValueError):
        return False
    return True


def _browser_for_new(config: Path) -> bool:
    """A new install or person signs in with the browser Settings chose, once
    one was chosen there (#302). Until one was, it is Automatic, written as
    such, so the first person's own choice, which a copied config carries,
    is never inherited. False when it could not be written, and the caller
    then fails rather than leave the copied one. Not on PaperPull Server,
    which offers none."""
    if server_mode.enabled():
        return True
    return _set_setting(config, "browser", _browser_global(_read_settings()))


def _set_free_port(config: Path) -> None:
    """A debugging port for a new install that no install or person beside
    it uses. A second person added before people had ports of their own
    from 9400 up was given their app's port plus 10, moved past only the
    ports in use then, so Chase Business's 9290 became 9300, the port the
    next new app took. Copied from that app's example, its config named
    9300 too, and the two attached to one browser, each signing in to the
    other's profile. add_account picks the port, the first free one at or
    above the example's."""
    mod = _account_module()
    free = getattr(mod, "free_cdp_url", None)
    if free is None or not server_mode.own_file(config):
        return
    with _CONFIG_WRITES:
        try:
            data = json.loads(server_mode.read_text(config, "utf-8-sig"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        url = free(config.parent, data.get("cdp_url"))
        if url:
            data["cdp_url"] = url
            _write_text(config, json.dumps(data, indent=2))


def _set_profile(config: Path, profile: str) -> None:
    """Where an install's signed-in browser profile lives. On PaperPull
    Server that is the profiles volume, since the install itself is in the
    shared folder, which anyone the share is open to can read. A run there
    takes the profile from the volume whatever the file says
    (paperpull_core.storage.server_profile_dir), so this keeps the file
    saying what is true."""
    if not server_mode.own_file(config):
        return
    with _CONFIG_WRITES:
        try:
            data = json.loads(server_mode.read_text(config, "utf-8-sig"))
        except (OSError, ValueError):
            return
        data["profile_dir"] = profile
        _write_text(config, json.dumps(data, indent=2))


def _set_owner(config: Path, owner: str) -> None:
    """The account holder's name, written once when the install is made.

    An app asks for this on its first run at a console. Started from this
    panel its stdin is closed, so it cannot ask and the name stays empty,
    and an empty name is the one thing that stops redaction taking a
    person's name out of a survey or a recording. So it is asked for
    here, where somebody is looking at a screen."""
    if not server_mode.own_file(config):
        return
    try:
        with _CONFIG_WRITES:
            data = json.loads(server_mode.read_text(config, "utf-8-sig"))
            if not isinstance(data, dict):
                return
            data["owner"] = owner[:80]
            _write_text(config, json.dumps(data, indent=2))
    except (OSError, ValueError):
        pass


def _write_text(path: Path, text: str) -> None:
    """path.write_text, and on PaperPull Server a new file moved into its
    place in a folder held inside the data folder, so a link left at the
    name in the shared folder is replaced rather than written through."""
    if server_mode.enabled():
        server_mode.write_in_data(path, text)
    else:
        path.write_text(text, encoding="utf-8")


def _replace_text(path: Path, text: str) -> None:
    """Written beside itself and moved into place, so a crash part way
    leaves the old file whole. On the server the file beside it is a new
    one of its own, never a fixed name a link could be left at."""
    if server_mode.enabled():
        server_mode.write_in_data(path, text)
        return
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _make_folder(folder: Path) -> None:
    """mkdir, held inside the data folder first on the server."""
    server_mode.hold_in_data(folder)
    folder.mkdir(parents=True, exist_ok=True)


def _copy_file(src: Path, dst: Path) -> None:
    """shutil.copy2, and on the server a copy written the way
    _write_text writes, which never writes through a link at dst. The file
    copied is read as a plain file of its own, never through a link, and
    its mode and times are set on the new file before it is moved into
    place, where shutil.copystat followed a link left at dst."""
    if not server_mode.enabled():
        shutil.copy2(src, dst)
        return
    data = server_mode.read_plain(src)
    st = os.lstat(src)
    server_mode.write_in_data(dst, data, mode=st.st_mode, times=(st.st_atime_ns, st.st_mtime_ns))


def _template_files(src: Path):
    """The files a template ships to an install, the same filter the first
    copy uses. Sorted, since rglob yields in whatever order the filesystem
    lists, which APFS does not keep by name, and the refresh reports these
    files in this order (#111)."""
    for item in sorted(src.rglob("*")):
        if item.is_dir():
            continue
        rel = item.relative_to(src)
        if any(_skip_template_part(part) for part in rel.parts):
            continue
        if _launcher_left_out(item):
            continue
        yield rel, item


def refresh_install_code(dst: Path, src: Path) -> list:
    """Bring one install's code up to the shipped version. Returns the
    files replaced.

    An install is made by copying a template once, and until this existed
    it was never touched again: a provider fix shipped in a release reached
    new installs only, and everyone who had already set the provider up
    kept running the code from the day they did. The first AT&T tester
    installed the release with the repair, clicked Diagnose, and sent back
    a survey from the old code, which is how this was found.

    Only what the template ships is compared, byte for byte, so config,
    progress, the PDFs and the browser profile are never in question. A
    file that differs is backed up under Backups/code-<time>/ before it is
    replaced, so an edited document_rules.json is a copy away."""
    replaced = []
    stamp = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    for rel, item in _template_files(src):
        target = dst / rel
        new = item.read_bytes()
        # On the server a file left as a link in the shared folder is
        # replaced and never read, so what it leads to is neither compared,
        # backed up into the share nor written.
        through_link = server_mode.enabled() and not server_mode.own_file(target)
        try:
            if not through_link and target.is_file() and server_mode.read_plain(target) == new:
                continue
        except (OSError, ValueError):
            continue
        if not through_link and target.is_file():
            bak = dst / "Backups" / ("code-" + stamp) / rel
            _make_folder(bak.parent)
            _copy_file(target, bak)
        _make_folder(target.parent)
        _copy_file(item, target)
        replaced.append(str(rel))
    replaced.extend(ensure_core(dst, stamp))
    replaced.extend("config.json: " + k for k in ensure_settings(dst, stamp))
    return replaced


def ensure_settings(dst: Path, stamp: str = "") -> list:
    """Settings the template has gained since this install was made.

    config.example.json becomes config.json once, when an install is
    created, and is never looked at again. So a setting added to a
    provider afterwards reaches new installs only, and everybody who set
    that provider up earlier carries on as though it did not exist. That
    is how the wrong-document check came to be switched on in six
    templates and off in all six installs.

    Only keys the install does not have are added. A value somebody
    changed is theirs and is never touched, and neither is a key the
    template has dropped, because an old setting still doing a job is
    not this function's business.

    The file is backed up before it is written, like the code is."""
    example, live = dst / "config.example.json", dst / "config.json"
    if not (example.is_file() and live.is_file()):
        return []
    if not (server_mode.own_file(live) and server_mode.own_file(example)):
        return []
    # Read and written as the panel's other writes of a config are.
    with _CONFIG_WRITES:
        return _add_settings(dst, example, live, stamp)


def _add_settings(dst: Path, example: Path, live: Path, stamp: str) -> list:
    try:
        template = json.loads(server_mode.read_text(example, "utf-8-sig"))
        current = json.loads(server_mode.read_text(live, "utf-8-sig"))
    except (OSError, ValueError):
        return []
    if not isinstance(template, dict) or not isinstance(current, dict):
        return []

    added = [k for k in template
             if k not in current and not str(k).startswith("//")]
    if not added:
        return []
    merged = dict(current)
    for key in added:
        merged[key] = template[key]
    if "cdp_url" in added:
        # Target had no port before 0.34.0, so a person added beside an
        # install from then could already hold the one the example brings.
        free = getattr(_account_module(), "free_cdp_url", None)
        url = free(dst, merged["cdp_url"]) if free else None
        if url:
            merged["cdp_url"] = url
    try:
        bak = dst / "Backups" / ("code-" + (stamp or "settings")) / "config.json"
        _make_folder(bak.parent)
        _copy_file(live, bak)
        _write_text(live, json.dumps(merged, indent=2) + "\n")
    except OSError:
        return []
    return added


def _site_packages(venv: Path):
    """Where a venv keeps its packages, on either platform."""
    for rel in ("Lib/site-packages", "lib/site-packages"):
        d = venv / rel
        if d.is_dir():
            return d
    for d in sorted(venv.glob("lib/python*/site-packages")):
        if d.is_dir():
            return d
    return None


def ensure_core(dst: Path, stamp: str = "") -> list:
    """The shared core inside one checkout install's venv, current.

    A checkout install carries its own copy of paperpull_core, and an
    entry script written against a newer core than that copy dies on
    Login over a keyword the copy never heard of. The package has no
    venv, its interpreter carries the core, so there is nothing to do.

    It also SEEDS the copy when there is none, which is the case for
    every provider added from this panel. setup.bat installs the core
    from the repo two folders up when the install sits inside it, or
    from a wheel the packaged build ships. An install made here has
    neither,
    so setup finished cleanly and left a venv that could not import
    anything. Found by adding Costco and running it.

    An install inside this checkout is the exception. Its setup.bat finds
    the core two folders up and installs it editable, so it already runs
    the checkout's core as it changes, and a copy put beside that wins
    every import. Nothing ever refreshed such a copy, since refresh_installs
    passes over the checkout's own apps, so every core change after the
    day it was made missed that app. So nothing is copied there, and a copy
    an earlier panel left is taken out."""
    if server_mode.enabled():
        # The server runs every app with the image's own core, and never an
        # install's venv, so a .venv in the shared folder is only something
        # a copy could be written through.
        return []
    core_src = HERE.parent / "core" / "paperpull_core"
    venv = dst / ".venv"
    if not core_src.is_dir() or not venv.is_dir():
        return []
    if _on_checkout_editable_core(dst):
        _drop_core_copy(venv)
        return []
    stamp = stamp or datetime.now().strftime("%Y-%m-%d-%H%M%S")
    pkg = None
    for init in venv.rglob("paperpull_core/__init__.py"):
        pkg = init.parent
        break
    if pkg is None:
        site = _site_packages(venv)
        if site is None:
            return []
        pkg = site / "paperpull_core"
        try:
            pkg.mkdir(parents=True, exist_ok=True)
        except OSError:
            return []
    out = []
    for item in sorted(core_src.glob("*.py")):
        target = pkg / item.name
        new = item.read_bytes()
        try:
            if target.is_file() and target.read_bytes() == new:
                continue
            if target.is_file():
                bak = dst / "Backups" / ("code-" + stamp) / "paperpull_core" / item.name
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, bak)
            shutil.copy2(item, target)
        except OSError:
            continue
        out.append("paperpull_core/" + item.name)
    return out


def _editable_core(venv: Path):
    """The core folder an editable install in this venv runs, or None.

    `pip install -e` leaves the package in its source folder and puts only
    a finder in site-packages, which Python asks after its own search of
    site-packages, so a paperpull_core folder there wins over it. pip
    records the install in the dist-info's direct_url.json (PEP 610), which
    says whether it is editable and where the source is. None as well when
    that source no longer holds a core, as after the checkout was moved,
    since then the venv has no core of its own to run, and when the source
    is the folder in site-packages itself, which is no editable install. A
    file this cannot read is passed over, so it never stops the listing."""
    site = _site_packages(venv)
    if site is None:
        return None
    for info in sorted(site.glob("paperpull_core-*.dist-info")):
        try:
            data = json.loads((info / "direct_url.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        dir_info = data.get("dir_info")
        if not (isinstance(dir_info, dict) and dir_info.get("editable") is True):
            continue
        try:
            url = urllib.parse.urlparse(str(data.get("url", "")))
            if url.scheme != "file" or url.netloc not in ("", "localhost"):
                continue
            pkg = Path(urllib.request.url2pathname(url.path)) / "paperpull_core"
            if ((pkg / "__init__.py").is_file()
                    and pkg.resolve() != (site / "paperpull_core").resolve()):
                return pkg
        except (OSError, ValueError):
            continue
    return None


def _on_checkout_editable_core(dst: Path) -> bool:
    """Whether an install sits inside the checkout this panel runs from and
    its venv runs the core as an editable install, which is what the app's
    own setup.bat makes there."""
    if _is_packaged():
        return False
    try:
        inside = dst.resolve().is_relative_to(HERE.parent.resolve())
    except OSError:
        return False
    return inside and _editable_core(dst / ".venv") is not None


def _drop_core_copy(venv: Path) -> bool:
    """Take out a paperpull_core folder sitting in site-packages over an
    editable install. pip keeps an editable package in its source folder,
    so only an earlier panel's ensure_core put one there. It is renamed off
    the import path in one step first, so a failure part way through never
    leaves half a package for an import to find, and then deleted. A link
    is someone's own doing and is left alone. True when a copy came out."""
    site = _site_packages(venv)
    if site is None:
        return False
    pkg = site / "paperpull_core"
    try:
        if not pkg.is_dir() or pkg.resolve() != pkg.parent.resolve() / pkg.name:
            return False
        gone = site / ("paperpull_core-panel-copy-%d" % time.time_ns())
        pkg.rename(gone)
    except OSError:
        return False
    shutil.rmtree(gone, ignore_errors=True)
    return True


_REFRESHED_ROOTS: set = set()


def refresh_installs(force: bool = False) -> dict:
    """Every install under the apps root, brought up to the shipped code,
    once per panel run per root. Returns {install folder: [files]} for the
    ones that changed. An install is matched to its template by the entry
    script's name, so a renamed folder still gets its provider's code."""
    if _SAMPLE is not None:
        # The sample's entry scripts are stubs and its folders are named
        # after providers, so this would happily fill it with real app code
        # and a Backups folder. Nothing in it is ever run, so nothing in it
        # needs updating.
        return {}
    root = apps_root()
    key = str(root)
    seeded = {} if _ubuntu() else _seed_missing_cores(root)
    if key in _REFRESHED_ROOTS and not force:
        return seeded
    _REFRESHED_ROOTS.add(key)
    tmpl_root = _templates_root()
    if tmpl_root is None or not root.is_dir():
        return seeded
    by_entry = {}
    for d in tmpl_root.iterdir():
        if d.is_dir():
            script = _entry_script(d)
            if script:
                by_entry[script.name] = d
    out = {}
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name in _RUNNING or (_ubuntu() and d.is_symlink()):
            continue
        script = _entry_script(d)
        src = by_entry.get(script.name) if script else None
        if src is None or src.resolve() == d.resolve():
            continue
        try:
            changed = refresh_install_code(d, src)
        except OSError:
            continue
        if changed:
            out.setdefault(d.name, []).extend(changed)
    return out


def _seed_missing_cores(root: Path) -> dict:
    """Any install whose venv has no core yet, given one.

    Cheap enough to do on every call, unlike the file sweep above, and it
    has to be, because setup.bat is run after the panel has already
    started and a memo would leave the answer a restart away."""
    out = {}
    if not root.is_dir():
        return out
    try:
        installs = sorted(root.iterdir())
    except OSError:
        return out
    for d in installs:
        if not d.is_dir() or d.name in _RUNNING or not _entry_script(d):
            continue
        venv = d / ".venv"
        if not venv.is_dir():
            continue
        # An install in this checkout on an editable core goes to ensure_core
        # even with a copy in it, which is how a copy an earlier panel left
        # there comes out. Nothing else ever looks at the checkout's own apps.
        if (not _on_checkout_editable_core(d)
                and any(True for _ in venv.rglob("paperpull_core/__init__.py"))):
            continue
        made = ensure_core(d)
        if made:
            out[d.name] = made
    return out


@app.get("/api/providers", dependencies=[Depends(_same_origin_only)])
def api_providers():
    installed = set()
    root = apps_root()
    # A fresh checkout's apps/ holds templates, none of them set up.
    if root.is_dir() and not fresh_checkout():
        installed = {d.name for d in root.iterdir() if d.is_dir() and _entry_script(d)}
    out = list_providers()
    apps = discover_apps() if installed else {}
    for p in out:
        p["installed"] = p["folder"] in installed
        if p.get("stores"):
            # A store provider is offered until every store has an account,
            # with the stores already set up left out of its store list.
            p["stores_set_up"] = _stores_set_up(p, apps)
            p["installed"] = len(p["stores_set_up"]) == len(p["stores"])
    suggested = (server_mode.data_root() if server_mode.enabled()
                 else apps_root() if _ubuntu() else Path.home() / "Documents" / "PaperPull")
    if os.environ.get("PAPERPULL_CONTRIB_DIR") and not _ubuntu():
        suggested = root
    return {"providers": out, "templates": _templates_root() is not None,
            "suggested_root": str(suggested), "server": server_mode.enabled()}


def _installs_made() -> None:
    """Called once the installs of a request are made and before the folder
    they are in is published, where a test can stop it."""


def _create_each(root: Path, slugs: list, stores: dict, owner: str, publish: bool):
    created, existed, configs = [], [], []
    for slug in slugs:
        if not isinstance(slug, str):
            continue
        store = stores.get(slug)
        result = create_install(root, slug, owner=owner,
                                store=store if isinstance(store, str) else "",
                                made=None if _ubuntu() else configs)
        (created if result == "created" else existed).append(slug)
    _installs_made()
    if publish:
        # The folder is published under the lock a browser save holds, and
        # the new configs are given the browser Settings holds by then. A
        # save that ran before looked at the folder the panel had, not this
        # one, and would have left them on the browser they were made with.
        with _BROWSER_SETTINGS:
            try:
                _set_apps_root(root)
            except OSError as e:
                raise HTTPException(500, "Could not save the folder (%s). Try again." % e)
            own, marks = _browser_own(root=_marks_root(root)), _browser_marks(root=_marks_root(root))
            unread = 0
            for config, first in configs:
                # A config that cannot be read now is not one somebody changed,
                # so it is kept as unpublished for the next try to finish.
                if not isinstance(_read_json(config), dict):
                    unread += 1
                    continue
                # Only a config still its own as made: no choice of its own, no
                # mark, and still the browser it was given. Anything a save
                # changed since is left as that save left it.
                key = (config.parent.name, "primary")
                if key in own or key in marks or _browser_of(
                        {"dir": str(config.parent), "accounts": ["primary"]}, "primary") != first:
                    continue
                if not _browser_for_new(config):
                    raise HTTPException(500, "The folder was saved, but the browser could not be "
                                             "saved in a new config. Try again.")
                # What it holds now is what this config is expected to hold,
                # so a try after a later failure knows its own write.
                _UNPUBLISHED[_config_key(config)] = _browser_global(_read_settings())
            if unread:
                raise HTTPException(500, "The folder was saved, but %d new %s could not be read, "
                                         "so %s browser was not updated. Try again."
                                    % (unread, "config" if unread == 1 else "configs",
                                       "its" if unread == 1 else "their"))
            # Only now the whole folder is published.
            for config, first in configs:
                _UNPUBLISHED.pop(_config_key(config), None)
    return created, existed


@app.post("/api/create", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
async def api_create(request: Request):
    """Make installs for the chosen providers under the chosen folder, and
    remember that folder. The folder is created if it does not exist, since a
    new user has no reason to have made one first.

    On PaperPull Server there is no choosing. Every install goes in the
    shared folder the container was given, whatever the page sent, and
    nothing is remembered, since the image sets that folder every start."""
    server = server_mode.enabled()
    if os.environ.get("APPS_ROOT") and not server and not _ubuntu():
        raise HTTPException(409, "PaperPull was started with APPS_ROOT set, so "
                                 "the folder cannot be changed here. Start it "
                                 "without APPS_ROOT to change it.")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    raw = str((body or {}).get("root") or "").strip().strip('"')
    if server:
        raw = str(server_mode.data_root())
    if _ubuntu() and not raw:
        raw = str(apps_root())
    owner = str((body or {}).get("owner") or "").strip()[:80]
    slugs = (body or {}).get("providers") or []
    if not isinstance(slugs, list) or not slugs:
        raise HTTPException(400, "Choose at least one provider.")
    # The same check the welcome makes on Continue (_root_problem), so the
    # two never disagree.
    root, problem = _root_problem(raw)
    if problem:
        raise HTTPException(400, problem)
    try:
        root.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise HTTPException(400, "Could not create that folder (%s). Choose a folder you can write to." % e)

    # The store chosen for each provider that has a store per country.
    stores = (body or {}).get("stores") or {}
    if not isinstance(stores, dict):
        raise HTTPException(400, "expected the stores as an object")
    # Off the event loop, since a browser save holds what each new config
    # waits for.
    created, existed = await to_thread.run_sync(_create_each, root, slugs, stores, owner,
                                                not server and not _ubuntu())
    global _STATUS_MOD
    _STATUS_MOD = None
    return {"root": str(root.resolve()), "created": created, "existed": existed,
            "owner": owner, "apps": _looks_like_installs(root)}


# -- a second person's account ------------------------------------------------
#
# The panel's Account dropdown lists config.<name>.json files beside an
# app's config.json, and every action passes the chosen one as --config, so
# a second account is its own folder, profile and port with nothing shared.
# Making one used to need a terminal, which a packaged Mac install does not
# put on the PATH. tools/add_account.py does the work, the same code the
# launcher's add-account command runs.

_ACCOUNT_MOD = None
_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


def _account_module():
    global _ACCOUNT_MOD
    if _ACCOUNT_MOD is not None:
        return _ACCOUNT_MOD or None
    import importlib.util
    for cand in _tool_places("add_account.py"):
        try:
            if not cand.is_file():
                continue
            spec = importlib.util.spec_from_file_location("paperpull_add_account", cand)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            _ACCOUNT_MOD = mod
            return mod
        except Exception:
            continue
    _ACCOUNT_MOD = False
    return None


@app.post("/api/account", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
async def api_account(request: Request):
    """Make config.<label>.json for one app, a second person's account with
    its own folder beside the first one's, its own browser profile and its
    own debugging port. The app must be one the panel discovered, the label
    is kept to a filename-safe slug, and an existing account is never
    overwritten, since its progress.json is someone's download history."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    body = body if isinstance(body, dict) else {}
    name = str(body.get("app") or "")
    label = str(body.get("label") or "").strip().lower()
    owner = str(body.get("owner") or "").strip()[:80]
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    if not _LABEL_RE.match(label):
        raise HTTPException(400, "Use lowercase letters, digits, - or _, starting with "
                                 "a letter or digit.")
    if label in ("primary", "example") or label in apps[name]["accounts"]:
        raise HTTPException(409, "%s already has a person called %s. Choose another name." % (name, label))
    app_dir = Path(apps[name]["dir"])
    dest = await to_thread.run_sync(_make_account, app_dir, label, owner)
    cfg = json.loads(server_mode.read_text(dest))
    global _STATUS_MOD
    _STATUS_MOD = None
    return {"app": name, "account": label, "config": dest.name,
            "output_dir": cfg.get("output_dir", ""), "cdp_url": cfg.get("cdp_url", ""),
            "owner": cfg.get("owner", "")}


@app.post("/api/account/done", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                             Depends(_not_in_sample)])
async def api_account_done(request: Request):
    """Take an account off the list until its next run or the time runs out,
    or put it back. Writes only this account's own note of it."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    body = body if isinstance(body, dict) else {}
    return await to_thread.run_sync(_save_done, body)


def _save_done(body: dict) -> dict:
    name = str(body.get("app") or "")
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    account = _account_named(apps[name], body.get("account"))
    try:
        root = _account_root(apps[name], account)
    except ValueError:
        raise HTTPException(404, "PaperPull cannot find this account's folder. Check its config.json, "
                                 "or remove the provider and add it again.")
    done_at = datetime.now().isoformat(timespec="seconds") if body.get("done") else ""
    _write_account_note(root, DONE_FILE, {"done_at": done_at})
    return {"app": name, "account": account, "done_at": done_at}


def _write_account_note(root: Path, name: str, data: dict) -> None:
    try:
        # As the panel's other notes in an account's folder are written, so
        # on PaperPull Server a folder that leads out of the data folder
        # through a link is refused rather than written into.
        _replace_text(root / name, json.dumps(data))
    except OSError as e:
        raise HTTPException(500, "Could not save that (%s). Check that its folder can be written to, then try again." % e)


def _set_aside_record(body: dict):
    """(the app, the account, its folder, the item's id, its record) from
    what the page sent, the id checked against the account's own records.
    Refused while a run, a Rename or a Move goes on that account, since
    each writes its records and moves its files, and a file open in a
    viewer is one a Rename or a Move on Windows cannot move."""
    name = str(body.get("app") or "")
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    account = _account_named(apps[name], body.get("account"))
    if (name, account) in _RUNS:
        raise HTTPException(409, "Wait for the run on %s to finish first." % _who(name, account))
    try:
        root = _account_root(apps[name], account)
    except ValueError:
        raise HTTPException(404, "PaperPull cannot find this account's folder. Check its config.json, "
                                 "or remove the provider and add it again.")
    records, key = _read_json(root / "progress.json"), str(body.get("id") or "")
    record = records.get(key) if isinstance(records, dict) else None
    if not isinstance(record, dict) or record.get("state") != TO_CHECK_STATE:
        raise HTTPException(404, "That document is no longer set aside. Reload the page.")
    return apps[name], account, root, key, record


@app.post("/api/account/check", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                              Depends(_not_in_sample)])
async def api_account_check(request: Request):
    """Say a person has checked one document a run set aside, or take that
    back. Writes only this account's own note of it."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    return await to_thread.run_sync(_save_checked, body if isinstance(body, dict) else {})


def _save_checked(body: dict) -> dict:
    _meta, _account, root, key, _record = _set_aside_record(body)
    checked = _checked_items(root)
    if body.get("checked"):
        checked[key] = datetime.now().isoformat(timespec="seconds")
    else:
        checked.pop(key, None)
    _write_account_note(root, CHECKED_FILE, checked)
    return {"id": key, "checked": checked.get(key, "")}


@app.post("/api/account/gap", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                            Depends(_not_in_sample)])
async def api_account_gap(request: Request):
    """Say a person knows a gap cannot be filled, so PaperPull stops warning
    about it, or take that back (#283). Writes only this account's own note
    of it. Nothing is deleted or downloaded, and nothing is logged, since a
    gap's key names the series' account."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    return await to_thread.run_sync(_save_accepted_gaps, body if isinstance(body, dict) else {})


def _save_accepted_gaps(body: dict) -> dict:
    name = str(body.get("app") or "")
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    account = _account_named(apps[name], body.get("account"))
    try:
        root = _account_root(apps[name], account)
    except ValueError:
        raise HTTPException(404, "PaperPull cannot find this account's folder. Check its config.json, "
                                 "or remove the provider and add it again.")
    keys, accepting = body.get("keys"), body.get("accepted")
    if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
        raise HTTPException(400, "expected the gaps to accept")
    if not isinstance(accepting, bool):
        raise HTTPException(400, "expected accepted to be true or false")
    # One series at a time, the one the page named, so an Accept never
    # quiets more than the person was shown.
    if accepting and len(keys) != 1:
        raise HTTPException(400, "Accept one gap at a time. Reload the page.")
    # The gaps there now, or None when they cannot be told. A scan that
    # fails is said in words of its own, as _account_row treats it, never
    # with what it raised, which can name the folder.
    mod, row, scanned = _status_module(), None, False
    if mod is not None:
        try:
            row, scanned = mod.scan_install(root, series=_gap_series_of(mod, apps[name])), True
        except Exception:
            row, scanned = None, False
    now = set(_gap_keys((row or {}).get("gaps"))) if scanned and row is not None else None
    if accepting and not scanned:
        raise HTTPException(503, "PaperPull could not read this account's history just now, so it cannot "
                                 "check that gap. Try again in a moment.")
    accepted = _accepted_gaps(root)
    if accepting:
        # Only a gap the account shows now, so a page read before a run
        # filled it, or a key made up, never hides another.
        if now is None or not set(keys) <= now:
            raise HTTPException(404, "That gap is not there now. Reload the page.")
        when = datetime.now().isoformat(timespec="seconds")
        accepted.update({k: when for k in keys})
    else:
        for k in keys:
            accepted.pop(k, None)
    # A gap since filled is forgotten, so it shows again if it comes back,
    # and the note keeps no more than the gaps there now. Only by a scan
    # that can be trusted, never one of a history being saved or read as
    # unreadable, nor while a run goes on that account and writes it.
    trusted = (now is not None and str(row.get("status") or "") != getattr(mod, "UNREADABLE", "unreadable")
               and (name, account) not in _RUNS)
    if trusted:
        accepted = {k: v for k, v in accepted.items() if k in now}
    _write_account_note(root, ACCEPTED_GAPS_FILE, accepted)
    return {"app": name, "account": account, "accepted": sorted(k for k in keys if k in accepted)}


@app.post("/api/account/check/open", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                                   Depends(_desktop_only), Depends(_not_in_sample)])
async def api_account_check_open(request: Request):
    """Open one document a run set aside in the computer's own viewer. Takes
    the record's id and never a path."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    return await to_thread.run_sync(_open_set_aside, body if isinstance(body, dict) else {})


def _open_set_aside(body: dict) -> dict:
    meta, account, root, _key, record = _set_aside_record(body)
    path = _set_aside_file(root, record, _not_for_documents(meta, account), Path(meta["dir"]))
    if path is None:
        raise HTTPException(404, "That file is not in this account's own folder now, so it does not "
                                 "open from here. Reload the page.")
    try:
        if sys.platform == "win32":
            os.startfile(str(path))  # noqa: S606
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
    except Exception as e:
        raise HTTPException(500, "Could not open the file (%s)." % e)
    return {"ok": True}


@app.post("/api/account/owner", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                              Depends(_not_in_sample)])
async def api_account_owner(request: Request):
    """Set the name on one account, the first person's or another's, in
    that account's own config, a copy kept in Backups first. An empty name
    clears it. Asked for here since only a console could ever ask an app
    for it, and the welcome asks once, for every provider at the same time."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    body = body if isinstance(body, dict) else {}
    # Off the event loop, as a config on a share may be slow to answer.
    return await to_thread.run_sync(_save_owner, body)


def _save_owner(body: dict) -> dict:
    name = str(body.get("app") or "")
    owner = str(body.get("owner") or "").strip()[:80]
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    account = _account_named(apps[name], body.get("account"))
    running = "Wait for the run on %s to finish first." % _who(name, account)
    if (name, account) in _RUNS:
        raise HTTPException(409, running)
    cfg_path = _account_config(apps[name], account)
    if not cfg_path.is_file():
        raise HTTPException(404, "That account has no settings yet. Sign in to it once with Open sign-in window first.")
    if not server_mode.own_file(cfg_path):
        raise HTTPException(409, "%s's settings file is a link in the shared folder, so the name was not changed." % name)
    current = _read_json(cfg_path)
    if not isinstance(current, dict):
        raise HTTPException(409, "%s's settings could not be read, so the name was not changed." % name)
    if str(current.get("owner") or "").strip() == owner:
        return {"app": name, "account": account, "owner": owner, "written": False}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    # Asked again under the lock that write takes, for a run started since.
    if not _write_config(cfg_path, "owner", owner, stamp, why="owner", keep_empty=True,
                         when=lambda _cfg: (name, account) not in _RUNS):
        if (name, account) in _RUNS:
            raise HTTPException(409, running)
        raise HTTPException(500, "The name could not be saved. Check that %s's folder can be written to, then try again." % name)
    return {"app": name, "account": account, "owner": owner, "written": True}


# Said of a provider's folder with no config.json, which a sign-in never
# writes. Setting a provider up copies its config.example.json to it, so
# only a folder made some other way has none, and the copy is what mends it.
NO_CONFIG_YET = ("%s has no config.json yet. In its folder, copy config.example.json to "
                 "config.json, then try again.")


def _make_account(app_dir: Path, label: str, owner: str) -> Path:
    # With the lock a browser save holds, so the person is made either before
    # that save lists the accounts or after it has chosen, never between.
    # Called off the event loop, since it can wait for that save.
    with _BROWSER_SETTINGS:
        # Asked again under the lock, since another request can have made
        # this person since the page was checked, and never written over.
        if _made_already(app_dir / ("config.%s.json" % label)):
            raise HTTPException(409, "%s already has a person called %s. Choose another name."
                                % (app_dir.name, label))
        return _make_account_now(app_dir, label, owner)


def _make_account_now(app_dir: Path, label: str, owner: str) -> Path:
    """config.<label>.json for a second person on an install, with its
    profile on the profiles volume on PaperPull Server. The label is
    checked by the caller. Returns the new config's path."""
    mod = _account_module()
    if mod is None:
        raise HTTPException(500, "This copy of PaperPull is missing add_account.py. Download PaperPull again to repair it.")
    if not (app_dir / "config.json").is_file():
        raise HTTPException(409, NO_CONFIG_YET % app_dir.name)
    if server_mode.enabled():
        # make_config copies the first person's config into the new one and
        # makes the new person's folder, so a config left as a link in the
        # shared folder would have what it leads to copied into the share,
        # and a folder that leads out would be made outside.
        base = app_dir / "config.json"
        if not server_mode.own_file(base):
            raise HTTPException(409, "%s's config.json is a link in the shared folder, so no "
                                     "person was added." % app_dir.name)
        try:
            first = json.loads(server_mode.read_text(base, "utf-8-sig"))
            server_mode.hold_in_data(
                app_dir / server_mode.with_home(mod.output_dir_for(app_dir, first, label)))
        except (OSError, ValueError, TypeError, AttributeError):
            raise HTTPException(409, "%s's folder for a second person would be outside the data "
                                     "folder, so no person was added." % app_dir.name)
    try:
        dest = mod.make_config(app_dir, label, owner=owner)
    except (Exception, SystemExit) as e:
        raise HTTPException(500, "Could not add this person (%s). Try again." % str(e).splitlines()[0][:160])
    if dest is None:
        raise HTTPException(409, NO_CONFIG_YET % app_dir.name)
    if server_mode.enabled():
        # make_config puts the profile in the account's own folder, which on
        # the server is the shared folder, so it moves to the profiles volume.
        _set_profile(Path(dest), server_mode.profile_for(app_dir.name, label))
    # A new person follows Settings' sign-in browser, never the first
    # person's own choice, which make_config copies with the rest (#302).
    if not _browser_for_new(Path(dest)):
        # The config just made goes again, since it holds the first person's
        # browser, and none is left that reads one the panel does not show.
        try:
            Path(dest).unlink()
        except OSError:
            pass
        raise HTTPException(500, "This person was not added, since their browser could not be "
                                 "saved in their config. Try again.")
    return Path(dest)


# -- moving to another computer (#67) -----------------------------------------
#
# Somebody who moves from the desktop app to PaperPull Server, or to a new
# computer, has a history that says what is already downloaded, and without
# it the new machine downloads every document again, which on the server
# hands every one of them to Paperless a second time. Export history writes
# that history, with each provider's and person's settings, into a file
# tools/migrate.py reads, and Import a history file sets up each provider
# and person the file names that is not set up here and folds the history
# in. No sign-in, browser profile or PDF is ever in the file.

_MIGRATE_MOD = None
_IMPORTING = threading.Lock()
# The file as the page sends it, base64 and all. A real archive of thirty
# providers exported to 330 KB.
HISTORY_MAX_BYTES = 16 * 1024 * 1024


def _migrate_module():
    """tools/migrate.py beside this panel, in a checkout, in the desktop
    package and in the server image alike. Never one from the apps root,
    which on the server is a folder the whole network may write to."""
    global _MIGRATE_MOD
    if _MIGRATE_MOD is not None:
        return _MIGRATE_MOD or None
    import importlib.util
    cand = HERE.parent / "tools" / "migrate.py"
    try:
        spec = importlib.util.spec_from_file_location("paperpull_migrate", cand)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _MIGRATE_MOD = mod
    except Exception:
        _MIGRATE_MOD = False
    return _MIGRATE_MOD or None


def _history_keep():
    """Which folders a history export or import may read and write. On
    PaperPull Server only those inside the data folder, wherever a config in
    the shared folder points, and only where progress.json is no link,
    since what was read through one would be exported or written back into
    the share. On the desktop every one, as before."""
    if not server_mode.enabled():
        return None
    return lambda where: (server_mode.inside_data(where)
                          and not server_mode.linked(Path(where) / "progress.json"))


def _history_outside(where: Path) -> bool:
    keep = _history_keep()
    return keep is not None and not keep(where)


def _migrate_or_fail():
    mod = _migrate_module()
    if mod is None:
        raise HTTPException(500, "This copy of PaperPull is missing migrate.py. Download PaperPull again to repair it.")
    return mod


@app.get("/api/history/export", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
def api_history_export():
    """The history file, handed to the browser. Written in memory, so no
    copy of it is left on this computer or in the server's shared folder."""
    mod = _migrate_or_fail()
    data, _ = mod.build(apps_root(), keep=_history_keep())
    if data is None:
        raise HTTPException(404, "Nothing is downloaded yet, so there is no history to export. Get new documents first.")
    name = "PaperPull history %s.ppz" % date.today().isoformat()
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="%s"' % name,
                             "Cache-Control": "no-store"})


async def _history_upload(request: Request):
    """(the export's manifest with its records, the root it goes into, and
    whether that root was chosen on the welcome page) from what the page
    sent, a JSON body holding the file in base64 and, on the welcome page,
    the folder chosen there."""
    import base64
    if int(request.headers.get("content-length") or 0) > HISTORY_MAX_BYTES:
        raise HTTPException(413, "That file is too large to be a history file. Choose the .ppz file that Export history saved.")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > HISTORY_MAX_BYTES:
            raise HTTPException(413, "That file is too large to be a history file. Choose the .ppz file that Export history saved.")
    try:
        data = json.loads(bytes(body).decode("utf-8"))
        raw = base64.b64decode(str(data.get("file") or ""), validate=True)
    except Exception:
        raise HTTPException(400, "expected the history file")
    mod = _migrate_or_fail()
    try:
        manifest = mod.read(raw)
    except mod.NotAnExport as e:
        raise HTTPException(400, str(e))
    root, chosen = _history_root(str(data.get("root") or "").strip().strip('"'))
    return mod, manifest, root, chosen


def _history_root(raw: str):
    """Where an import goes. The shared folder on PaperPull Server, the
    folder chosen on the welcome page when it sent one, otherwise the apps
    root the panel is on. (root, whether it was chosen here)."""
    if server_mode.enabled():
        return server_mode.data_root(), False
    if _ubuntu():
        if raw and Path(raw).expanduser() != apps_root():
            raise HTTPException(409, "Import history into this edition's own provider folder.")
        return apps_root(), False
    # A fresh checkout's apps/ is its templates, so nothing is imported there.
    if _in_fresh_checkout_apps(Path(raw).expanduser() if raw else apps_root()):
        raise HTTPException(400, CHECKOUT_APPS)
    if not raw:
        return apps_root(), False
    root = Path(raw).expanduser()
    if not root.is_absolute():
        raise HTTPException(400, "Give the full path, starting from the drive (C:\\) or from /.")
    if os.path.normcase(str(root)) == os.path.normcase(str(apps_root())):
        return apps_root(), False
    if os.environ.get("APPS_ROOT"):
        raise HTTPException(409, "PaperPull was started with APPS_ROOT set, so "
                                 "the folder cannot be changed here. Start it "
                                 "without APPS_ROOT to change it.")
    return root, True


def _apply_settings(mod, cfg_path: Path, install: Path, settings: dict, slug: str = "") -> list:
    """A file's settings, written into a config the import just made. Only
    what tools/migrate.py allows for this install, a file name pattern only
    when it passes the same check the File names tab makes, an address only
    on the provider's own site, and never the folders, profile, browser or
    port, which belong to this computer. The app's url_settings are read
    from PaperPull's own copy of the provider, slug, which nobody who can
    write to the shared folder can change. Returns the addresses left out."""
    left_out: list = []
    if not server_mode.own_file(cfg_path):
        return left_out
    naming = _naming()
    tmpl_root = _templates_root()
    source = tmpl_root / slug if (slug and tmpl_root is not None) else install
    with _CONFIG_WRITES:
        cfg = _read_json(cfg_path)
        if not isinstance(cfg, dict):
            return left_out
        take = mod.settings_to_apply(install, cfg, settings,
                                     check_pattern=naming.check if naming else None,
                                     url_settings=mod.url_settings_of(source), left_out=left_out)
        if not take:
            return left_out
        cfg.update(take)
        _replace_text(cfg_path, json.dumps(cfg, indent=2) + "\n")
    return left_out


def _left_out_note(left_out: list) -> str:
    """What the import says of addresses it did not write. The address is
    not repeated, since a provider's own address can name an employer.
    "kind_folders" is said apart, since it was left out for another reason
    (tools/migrate.py settings_to_apply)."""
    addresses = sorted(set(k for k in left_out
                           if k not in ("kind_folders", "account_aliases", "kind_aliases",
                                        "shared_kind_aliases")))
    said = []
    if addresses:
        said.append("Its %s was left out, since it is not an address on the provider's own "
                    "site. Set it in the provider's settings." % " and ".join(addresses))
    if "kind_folders" in left_out:
        said.append("Filing documents with no folder for each kind was left out, since it "
                    "needs a documents folder of the account's own, and the documents folder "
                    "is not carried from another computer. Set a documents folder here first, "
                    "then put \"kind_folders\": false in its config.json again.")
    refused = left_out.count("account_aliases")
    if refused:
        # By count, never by an account's name or its alias (#281).
        one = refused == 1
        said.append("%s left out, since this copy of PaperPull would refuse %s, and every "
                    "run that saves or moves documents would stop. Write %s again in "
                    "config.json, as docs/file-naming.md says."
                    % ("Its account_aliases map was" if one
                       else "%d account_aliases maps were" % refused,
                       "it" if one else "them", "it" if one else "them"))
    for key in ("kind_aliases", "shared_kind_aliases"):
        refused = left_out.count(key)
        if not refused:
            continue
        one = refused == 1
        said.append("%s left out, since this copy of PaperPull would refuse %s, and every "
                    "run that saves or moves documents would stop. Write %s again in "
                    "config.json, as docs/file-naming.md says."
                    % ("Its %s map was" % key if one
                       else "%d %s maps were" % (refused, key),
                       "it" if one else "them", "it" if one else "them"))
    return " ".join(said)


def _template_for(entry: dict, providers: list):
    want = entry["provider"].lower()
    for p in providers:
        if p["provider"].lower() == want and entry.get("kind") in (None, p["kind"]):
            return p
    return None


def _history_place(mod, entry, places, providers, root: Path, apply: bool):
    """Where a provider or person the file names will keep its history when
    nothing here does yet, set up when apply is true. (place, why not)."""
    tmpl = _template_for(entry, providers)
    if tmpl is None:
        return None, "this version of PaperPull has no %s" % entry["provider"]
    # The addresses _apply_settings left out, said in the import's row.
    left_out: list = []
    account = entry["account"]
    if account != "primary" and (not _LABEL_RE.match(account) or account == "example"):
        return None, "its person's label cannot be used here"
    want = tmpl["provider"].lower()
    # A provider with a store per country keeps each store's history in an
    # install of that store, never another's, so Amazon's amazon.de orders
    # never join its amazon.com history.
    # A file from before 0.68.0 names no store of its own, and its settings
    # carry the one the install read, when it was not made with --minimal.
    store = ""
    if tmpl.get("stores"):
        raw = entry.get("store") or (entry.get("settings") or {}).get(tmpl["store_setting"])
        store = _store_named(tmpl, raw)
        if raw and not store:
            return None, "PaperPull has no %s store %s" % (tmpl["provider"], str(raw)[:40])
    # A place whose store could not be read is taken as before stores were
    # told apart, as match() takes it.
    first = next((p for p in places if p["provider"].lower() == want and p["account"] == "primary"
                  and (not store or p.get("store", tmpl.get("store_default")) in ("", store))), None)
    if first is None:
        folder = _folder_for_store(root, tmpl, store) if store else tmpl["folder"]
        install = root / folder
        if install.exists():
            return None, "a folder named %s is already there" % folder
        where = install
        if apply:
            root.mkdir(parents=True, exist_ok=True)
            owner = entry["settings"].get("owner") if account == "primary" else ""
            if create_install(root, tmpl["slug"], owner=str(owner or "")[:80], store=store) != "created":
                return None, "a folder named %s is already there" % folder
            if account == "primary":
                left_out = _apply_settings(mod, install / "config.json", install,
                                           entry["settings"], tmpl["slug"])
            cfg = _read_json(install / "config.json") or {}
            where = mod.output_dir_of(install, cfg, tmpl["provider"])
        if _history_outside(where):
            return None, "its folder is outside the data folder"
        have = mod.history_at(where)
        if have is None:
            return None, "the history already in %s could not be read" % where.name
        first = {"folder": where.name, "install": install.name, "account": "primary",
                 "provider": tmpl["provider"], "kind": tmpl["kind"], "path": where,
                 "records": have, "settings": {}, "config": install / "config.json",
                 "store": store, "store_setting": tmpl.get("store_setting") or "",
                 "store_default": tmpl.get("store_default") or "", "made": True}
        places.append(first)
        if account == "primary":
            first["note"] = _left_out_note(left_out)
            return first, ""
    if first.get("config") is None:
        return None, "its first person's folder has no app to add a person to"
    install = root / first["install"]
    # lexists, since a link left at the name with nothing at its end is
    # not there to exists(), and the config made next was written through it.
    if os.path.lexists(install / ("config.%s.json" % account)):
        # There, and its history could not be read, so it was not listed.
        # Never written over, since it is somebody's account.
        return None, "%s already has a person called %s" % (install.name, account)
    # The folder the person gets, asked of add_account, which makes it, and
    # read before anything is made. It can already hold their history, left
    # behind when the provider was removed, and that is added to, never
    # written over.
    cfg = (_read_json(install / "config.json")
           or _read_json(_templates_root() / tmpl["slug"] / "config.example.json") or {})
    acct = _account_module()
    rel = (acct.output_dir_for(install, cfg, account) if acct
           else str(Path("..") / ("%s - %s" % (install.name, account))))
    where = mod.output_dir_of(install, {"output_dir": rel}, tmpl["provider"])
    if _history_outside(where):
        return None, "its folder is outside the data folder"
    have = mod.history_at(where)
    if have is None:
        return None, "the history already in %s could not be read" % where.name
    owner = str(entry["settings"].get("owner") or "")[:80]
    if apply:
        dest = _make_account(install, account, owner)
        left_out = _apply_settings(mod, dest, install, entry["settings"], tmpl["slug"])
        made = mod.output_dir_of(install, _read_json(dest) or {}, tmpl["provider"])
        if _history_outside(made):
            return None, "its folder is outside the data folder"
        if made != where:
            where, have = made, mod.history_at(made) or {}
    place = {"folder": where.name, "install": install.name, "account": account,
             "provider": tmpl["provider"], "kind": tmpl["kind"], "path": where,
             "records": have, "settings": {}, "config": install / ("config.%s.json" % account),
             "made": True}
    place["note"] = _left_out_note(left_out)
    places.append(place)
    return place, ""


def _history_walk(mod, manifest: dict, root: Path, apply: bool) -> list:
    """What importing the file does here, one row for each provider and
    person it names, done when apply is true. The plan and the import are
    this same walk, so they cannot disagree."""
    providers = list_providers()
    places = mod.scan(root, _history_keep()) if root.is_dir() else []
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    rows = []
    for entry in manifest["apps"]:
        incoming = entry["incoming"]
        row = {"provider": entry["provider"], "account": entry["account"],
               "records": len(incoming or {}),
               "downloaded": sum(1 for r in (incoming or {}).values() if mod._done(r))}
        rows.append(row)
        if incoming is None:
            row.update(action="skipped", why="its history is missing from the file")
            continue
        place = mod.match(entry, places)
        how = "fill in"
        if place is None:
            try:
                place, why = _history_place(mod, entry, places, providers, root, apply)
            except (OSError, HTTPException) as e:
                place, why = None, "it could not be set up, %s" % (
                    e.detail if isinstance(e, HTTPException) else e)
            if place is None:
                row.update(action="skipped", why=why)
                continue
            how = "set up" if entry["account"] == "primary" else "add person"
        row["action"] = how
        note = place.pop("note", "")
        if note:
            row["note"] = note
        if place["account"] != "primary":
            row["account"] = place["account"]
        records, added, updated = mod.merged(place, entry, manifest)
        row.update(new=added, marked=updated, known=len(place["records"]))
        if apply and (added or updated):
            try:
                if server_mode.enabled():
                    mod.write_history(place["path"], records, stamp,
                                      write=server_mode.write_in_data)
                else:
                    mod.write_history(place["path"], records, stamp)
            except OSError as e:
                row.update(failed="its history could not be written, %s" % e)
                continue
            place["records"] = records
    return rows


@app.post("/api/history/plan", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
async def api_history_plan(request: Request):
    """What Import would do with a history file. Writes nothing."""
    mod, manifest, root, _ = await _history_upload(request)
    rows = await to_thread.run_sync(_history_walk, mod, manifest, root, False)
    return {"root": str(root), "rows": rows, "made": manifest.get("created") or "",
            "version": manifest.get("version") or ""}


@app.post("/api/history/import", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
async def api_history_import(request: Request):
    """Set up each provider and person a history file names that is not
    set up here, with their settings, and fold in what each had already
    downloaded, so nothing it had is downloaded here again. A progress.json
    already here is backed up before it is written, and nothing is ever
    taken out of one."""
    mod, manifest, root, chosen = await _history_upload(request)
    # Taken, then the runs asked, with nothing awaited between, and a run
    # asks whether an import holds it just before it counts itself running
    # (_start_run), so the two never overlap. A run reads progress.json when
    # it starts and writes it as it goes, over what an import wrote.
    if _UPDATE_RESTARTING:
        raise HTTPException(409, _RESTARTING_SAYS)
    if not _IMPORTING.acquire(blocking=False):
        raise HTTPException(409, "An import is already going. Wait for it to finish.")
    if _RUNNING:
        _IMPORTING.release()
        raise HTTPException(409, "A run is going. Import once it has finished.")
    try:
        rows = await to_thread.run_sync(_history_walk, mod, manifest, root, True)
    finally:
        _IMPORTING.release()
    # A folder chosen on the welcome page is remembered once it holds what
    # was imported, set up now or already there.
    if chosen and any(r.get("action") in ("set up", "add person", "fill in")
                      and not r.get("failed") for r in rows):
        try:
            await to_thread.run_sync(_set_apps_root, root)
        except OSError as e:
            raise HTTPException(500, "The import is done, but the folder could not be "
                                     "remembered (%s)." % e)
    global _STATUS_MOD
    _STATUS_MOD = None
    return {"root": str(root), "rows": rows}


# -- stopping a recording -----------------------------------------------------

def _diagnostics_of(meta: dict, account: str = "primary") -> Path:
    """An account's Diagnostics folder, wherever its config sends output. A
    second person's config sends theirs to their own folder, which is where
    their recording waits and their failure file is written. Found the way
    a run's own folder is found, so a config that names no usable folder
    raises ValueError rather than lead to the first person's folder."""
    return _account_root(meta, account) / "Diagnostics"


def _account_named(meta: dict, account) -> str:
    """The account a request names, only one the panel itself found for
    that app, so a name from the page can never point at another folder."""
    account = str(account or "primary")
    if account not in (meta.get("accounts") or ["primary"]):
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    return account


def _latest_failure(meta: dict, account: str = "primary", pattern: str = "failure-*.json"):
    """The newest failure file an app wrote, if it wrote one recently.
    `pattern` finds the survey Diagnose writes, or the recording, the same
    way.

    A run that stops early writes one of these by itself. It is the most
    useful thing a tester can attach and the easiest to never notice, so
    the panel offers it rather than leaving a path in a console.

    Recent means this hour. An older one belongs to a run nobody is
    looking at any more, and offering that would have somebody attach the
    wrong failure to the right issue."""
    import time

    def written(path):
        # failure-<command>-<YYYYmmdd>-<HHMMSS>.json. The command comes first,
        # so names sort by command, and a Pilot's older file sorted after a
        # Discover's newer one. The time the name carries decides, and the
        # file's own time where a name carries none.
        parts = path.stem.split("-")
        stamp = "".join(parts[-2:])
        if len(parts) >= 4 and len(stamp) == 14 and stamp.isdigit():
            return stamp
        try:
            return time.strftime("%Y%m%d%H%M%S", time.localtime(path.stat().st_mtime))
        except OSError:
            return ""
    try:
        inside = _inside(meta, account, "Diagnostics")
        found = sorted(Path(inside).glob(pattern), key=written)
    except (OSError, ValueError):
        return None
    for path in reversed(found):
        fd = _open_plain(path, inside)
        if fd is None:
            continue
        try:
            if time.time() - os.fstat(fd).st_mtime < 3600:
                return path
        except OSError:
            continue
        finally:
            os.close(fd)
    return None


@app.get("/api/failure/latest", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_failure_latest(app: str = "", account: str = "primary"):
    """Whether the run that just stopped left a file worth attaching."""
    apps = discover_apps()
    if app not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    found = _latest_failure(apps[app], _account_named(apps[app], account))
    if found is None:
        return {"found": False}
    return {"found": True, "name": found.name}


@app.post("/api/failure/reveal", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_desktop_only)])
async def api_failure_reveal(request: Request):
    """Show that file in the file manager, selected. Takes no path from the
    page, only the app name and which kind of file, the failure file, or a
    support report's survey or a recording (REPORT_FILES) by the action
    that wrote it, and finds the file here the same way, so a person sent
    to attach one lands on it rather than among the files beside it."""
    body = await request.json()
    name = str((body or {}).get("app") or "")
    kind = str((body or {}).get("kind") or "failure")
    if kind != "failure" and kind not in REPORT_FILES:
        raise HTTPException(400, "unknown kind of file")
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    pattern = REPORT_FILES.get(kind, "failure-*.json")
    found = _latest_failure(apps[name], _account_named(apps[name], (body or {}).get("account")), pattern)
    if found is None:
        raise HTTPException(404, "There is no recent file about what went wrong." if kind == "failure"
                            else "There is no recent file to attach. Make the report again.")
    try:
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(found)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(found)])
        else:
            subprocess.Popen(["xdg-open", str(found.parent)])
    except Exception as e:
        raise HTTPException(500, "Could not open the folder (%s)." % e)
    return {"ok": True}


@app.get("/api/failure/download", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_failure_download(app: str = "", account: str = "primary"):
    """On PaperPull Server, the newest failure file of one app, handed to the
    browser to attach to an issue. Only the app's name comes from the page,
    and the file is found here the way reveal finds it."""
    if not server_mode.enabled():
        raise HTTPException(404)
    apps = discover_apps()
    if app not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    account = _account_named(apps[app], account)
    found = _latest_failure(apps[app], account)
    if found is None:
        raise HTTPException(404, "There is no recent file about what went wrong.")
    return _handed(apps[app], account, "Diagnostics", found)


# On PaperPull Server the data folder is usually a share others can write
# to, and the container also holds every signed-in browser profile. A link
# planted in the share, as a file or as a folder the panel reads from, would
# hand the browser a file from anywhere the server can read, cookies among
# them. So a file the panel hands over is opened without following a link
# and judged by what the open reached, and it is sent from that same open,
# so nothing swapped in after the check is read.

def _same(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _inside(meta: dict, account: str, name: str) -> str:
    """Where a file the panel hands over has to be, the account's own folder,
    resolved, with `name` joined on and not resolved, so a folder of that
    name that is a link leads nowhere this accepts. On the server the
    account's folder has to be inside the shared data folder. ValueError
    when it cannot be told or is not."""
    root = os.path.realpath(_account_root(meta, account))
    if server_mode.enabled():
        data = os.path.realpath(server_mode.data_root())
        if os.path.commonpath([_same(root), _same(data)]) != _same(data):
            raise ValueError("the account's folder is outside the data folder")
    return os.path.join(root, name)


def _open_plain(path, inside: str):
    """An open handle on a file of its own inside `inside`, or None. Not a
    link, not reached through one, not one of several hard links to one
    file, and judged by the file the open reached (/proc/self/fd on Linux).
    Anything but a plain file, a named pipe or a device, is refused before
    it is opened, and the open never waits, since opening a pipe waits for
    a writer and would hold the panel's thread for good."""
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
             | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0))
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        fd = os.open(path, flags)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError("not a file of its own")
        # On Linux, where the server runs, only what the open reached
        # counts, and a /proc that cannot be read refuses. Elsewhere, the
        # desktop, the path is resolved.
        if sys.platform.startswith("linux"):
            real = os.readlink("/proc/self/fd/%d" % fd)
        else:
            real = os.path.realpath(path)
        if os.path.commonpath([_same(real), _same(inside)]) != _same(inside):
            raise ValueError("outside")
        return fd
    except (OSError, ValueError):
        os.close(fd)
        return None


def _attachment(name: str) -> dict:
    return {"Content-Disposition": "attachment; filename*=utf-8''%s" % urllib.parse.quote(name)}


# A support report, a recording or a failure file is a few kilobytes. Far
# more is not one of them.
HANDED_MOST = 20 * 1024 * 1024


def _handed(meta: dict, account: str, name: str, path: Path) -> Response:
    """One small file from the account's `name` folder, read from the one
    open that was checked (_open_plain)."""
    try:
        inside = _inside(meta, account, name)
    except ValueError:
        raise HTTPException(404, "That account's folder cannot be read here.")
    fd = _open_plain(path, inside)
    if fd is None:
        raise HTTPException(404, "That file cannot be downloaded.")
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(HANDED_MOST + 1)
    if len(data) > HANDED_MOST:
        raise HTTPException(413, "That file is too large to be a report.")
    kind = "application/json" if path.suffix.lower() == ".json" else "application/octet-stream"
    return Response(content=data, media_type=kind, headers=_attachment(path.name))


# What Diagnose and Record write that may leave the machine, by the run's
# action. The survey is the file Diagnose says to attach, and the recording
# is built from the same fixed word list. A screenshot is not on this list,
# since it is a picture of the page and stays where it was taken.
REPORT_FILES = {"diagnose": "survey-*.json", "record": "recording.json"}


@app.get("/api/diagnostics/download", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_diagnostics_download(app: str = "", account: str = "primary", action: str = ""):
    """On PaperPull Server, the file a support report or a recording wrote
    in the last hour, handed to the browser to attach to an issue, where
    the desktop opens the folder. Only the app, the account and which of
    the two come from the page, and the file is found here."""
    if not server_mode.enabled():
        raise HTTPException(404)
    if action not in REPORT_FILES:
        raise HTTPException(400, "diagnose or record")
    apps = discover_apps()
    if app not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    account = _account_named(apps[app], account)
    found = _latest_failure(apps[app], account, REPORT_FILES[action])
    if found is None:
        raise HTTPException(404, "There is no file from the last hour to download. Run it again, "
                                 "then download its file.")
    return _handed(apps[app], account, "Diagnostics", found)


def _set_aside(meta: dict, account: str):
    """Every file in an account's Manual Review folder, as (path, name in
    the zip), hidden ones left out, and where they must be (_inside). Each
    is checked again as it is opened (_open_plain). A Manual Review that is
    a link holds nothing."""
    try:
        inside = _inside(meta, account, "Manual Review")
    except ValueError:
        raise HTTPException(404, "That account's folder cannot be read here.")
    out = []
    if os.path.islink(inside):
        return out, inside
    for here, dirs, files in os.walk(inside):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and not os.path.islink(os.path.join(here, d)))
        for name in sorted(files):
            if not name.startswith("."):
                path = Path(here) / name
                out.append((path, "Manual Review/" + path.relative_to(inside).as_posix()))
    return out, inside


# The most the set-aside zip holds. Far past any folder of set-aside
# documents, and it keeps a planted giant from filling the server's disk.
ASIDE_MOST = 2 * 1024 ** 3


def _zip_time(seconds: float) -> tuple:
    """A file's time as a zip can hold it, 1980 to 2107."""
    try:
        when = time.localtime(seconds)[:6]
    except (OverflowError, OSError, ValueError):
        when = (1980, 1, 1, 0, 0, 0)
    return min(max(when, (1980, 1, 1, 0, 0, 0)), (2107, 12, 31, 23, 59, 58))


def _zip_name(arc: str) -> str:
    """A name in the zip no unzip can take out of its folder. A backslash
    is a separator to a Windows unzip, and a Linux file name may hold one."""
    return arc.replace("\\", "_")


@app.get("/api/aside/download", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_aside_download(app: str = "", account: str = "primary"):
    """On PaperPull Server, the documents an account has set aside for a
    look, in one zip, where the desktop opens the provider's folder. They
    sit in the account's Manual Review folder, where a run puts a document
    it would not file under a name it could be wrong about."""
    if not server_mode.enabled():
        raise HTTPException(404)
    apps = discover_apps()
    if app not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    files, inside = _set_aside(apps[app], _account_named(apps[app], account))
    named = "%s set aside.zip" % (app if account == "primary" else "%s %s" % (app, account))
    # A file of no name, which the system removes when it is closed or the
    # panel ends, so a download cut short leaves nothing behind.
    out = tempfile.TemporaryFile()
    put = 0
    try:
        # Stored, not compressed, since a PDF already is.
        total = 0
        with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
            for path, arc in files:
                fd = _open_plain(path, inside)
                if fd is None:
                    continue
                with os.fdopen(fd, "rb") as fh:
                    st = os.fstat(fh.fileno())
                    total += st.st_size
                    if total > ASIDE_MOST:
                        raise HTTPException(413, "What is set aside is too large to download "
                                                 "here. Copy it from the Manual Review folder "
                                                 "on the server.")
                    info = zipfile.ZipInfo(_zip_name(arc), date_time=_zip_time(st.st_mtime))
                    with z.open(info, "w", force_zip64=True) as dest:
                        shutil.copyfileobj(fh, dest, 1024 * 1024)
                put += 1
    except BaseException:
        out.close()
        raise
    if not put:
        out.close()
        raise HTTPException(404, "Nothing is set aside for this account now.")
    out.seek(0)

    def chunks():
        try:
            while True:
                part = out.read(1024 * 1024)
                if not part:
                    return
                yield part
        finally:
            out.close()
    return StreamingResponse(chunks(), media_type="application/zip", headers=_attachment(named))


# A recording run is told its id in this, the name paperpull_core.recorder
# reads, and its Stop is written to STOP_FILE-<id>, a file no other
# recording watches or removes, even another account's in the same folder.
RECORDING_ENV = "PAPERPULL_RECORDING_ID"
STOP_FILE = ".stop-recording"


@app.post("/api/record/stop", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
async def api_record_stop(request: Request):
    """End a recording that is waiting on us.

    A recording has no natural end, so the app waits. At a console it
    waits on Enter. Started from here its input is closed, so it watches
    for this file instead. Writing it is the Stop button."""
    body = await request.json()
    name = str((body or {}).get("app") or "")
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    account = _account_named(apps[name], (body or {}).get("account"))
    try:
        target = _diagnostics_of(apps[name], account)
    except ValueError:
        raise HTTPException(404, "PaperPull cannot find this account's folder. Check its config.json, "
                                 "or remove the provider and add it again.")
    # A Stop names the recording it is for, and only the one the panel is
    # running now gets its file. One that names none could be from a tab
    # that never knew which recording it stopped, so it is refused. One for
    # an earlier recording, arriving late, writes nothing.
    run = (body or {}).get("run")
    if not isinstance(run, str) or not run:
        raise HTTPException(400, "This Stop does not say which recording it is for. "
                                 "Reload the page, then press Stop recording again.")
    if run != (_RUNS.get((name, account)) or {}).get("recording"):
        return {"app": name, "stopping": False}
    try:
        _make_folder(target)
        _write_text(target / (STOP_FILE + "-" + run), "stop\n")
    except OSError as e:
        raise HTTPException(500, "Could not stop the recording (%s). Press Stop recording again." % e)
    return {"app": name, "stopping": True}


# -- removing a provider ------------------------------------------------------
#
# The one action in this panel that could destroy something, so it does not.
# The install folder is MOVED into Removed/ beside the others, where the panel
# no longer lists it, and nothing inside it is touched. PDFs not yet filed
# elsewhere, the download history, the signed-in browser profile, all of it is
# still there for whoever wants to delete it deliberately with a file manager.
# A provider somebody stopped needing is not the same as a provider whose
# records they want gone, and the panel should not guess which.

REMOVED_DIR = "Removed"


def _removal_summary(folder: Path) -> dict:
    pdfs = 0
    for p in folder.rglob("*.pdf"):
        if ".venv" not in p.parts and "browser-profile" not in str(p):
            pdfs += 1
    history = 0
    try:
        raw = json.loads(server_mode.read_text(folder / "progress.json", "utf-8-sig"))
        history = sum(1 for v in raw.values() if isinstance(v, dict)) if isinstance(raw, dict) else 0
    except (OSError, ValueError):
        pass
    profile = any(d.is_dir() and "browser-profile" in d.name for d in folder.iterdir())
    return {"pdfs": pdfs, "history": history, "profile": profile}


def _free_removed_name(dest_dir: Path, name: str, stamp: str, taken) -> Path:
    """Where Remove moves an install, Removed/<name>, or with the time when
    that is taken, and a number after it when that is taken too. taken is
    lexists on the server, where a link left at a name, the dated one as
    well, which anybody can guess to the second, has the whole install
    moved into wherever it leads."""
    dest = dest_dir / name
    if not taken(dest):
        return dest
    dest = dest_dir / ("%s (%s)" % (name, stamp))
    n = 2
    while taken(dest):
        dest = dest_dir / ("%s (%s %d)" % (name, stamp, n))
        n += 1
    return dest


@app.post("/api/remove", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
async def api_remove(request: Request):
    """Move an install out of the list. The name must be one the panel
    itself discovered, so nothing outside the root can ever be named."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    name = str((body or {}).get("app") or "")
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    if name in _RUNNING:
        raise HTTPException(409, "That provider is running. Wait for it to finish, "
                                 "or close the tab it is running in.")
    src = Path(apps[name]["dir"])
    root = apps_root()
    if src.parent.resolve() != root.resolve():
        raise HTTPException(400, "That folder is not directly inside the PaperPull folder.")

    summary = _removal_summary(src)
    dest_dir = root / REMOVED_DIR
    # On the server a link left at the name counts as taken, and Removed is
    # held inside the data folder, since a move to another disk copies the
    # whole install to wherever a link would lead.
    taken = os.path.lexists if server_mode.enabled() else os.path.exists
    dest = _free_removed_name(dest_dir, name, datetime.now().strftime("%Y%m%d-%H%M%S"), taken)
    try:
        _make_folder(dest_dir)
        shutil.move(str(src), str(dest))
    except OSError as e:
        raise HTTPException(500, "Could not move the folder (%s). Close any file open "
                                 "from it and its sign-in window, then try again." % e)
    global _STATUS_MOD
    _STATUS_MOD = None
    return {"app": name, "moved_to": str(dest), **summary}


def _build_cmd(app_meta: dict, account: str, action: str, scope_flags=(), redownload=False):
    if action not in ACTIONS:
        raise HTTPException(400, "unknown action")
    if account not in app_meta["accounts"]:
        raise HTTPException(400, "That account is no longer here. Reload the page.")
    flags = []
    for f in ACTIONS[action]["flags"]:
        flags.append(app_meta["login_flag"] if f == "__LOGIN__" else f)
    if action != "login":
        flags += list(scope_flags)
    if redownload is not False:
        # _redownload_ok has said yes before this is reached. This is the
        # last word on the command line itself, so nothing that skipped
        # that check can put the flag on any other action.
        if redownload is not True or action not in REDOWNLOAD_ACTIONS:
            raise ValueError("%s goes only on %s" % (REDOWNLOAD_FLAG, " and ".join(REDOWNLOAD_ACTIONS)))
        flags.append(REDOWNLOAD_FLAG)
    return _command(app_meta, account, flags)


def _command(app_meta: dict, account: str, flags: list) -> list:
    """The command that runs an app's own script with these flags, for
    this account."""
    interp = [app_meta["python"]]
    if server_mode.enabled():
        # -P keeps the current directory and the script's own directory off
        # sys.path, so nothing in the /data folder is ever importable. The
        # trusted template folder reaches the run through PYTHONPATH, set in
        # _run_env, which -P still honors (unlike -I, which would drop it).
        interp.append("-P")
    cmd = [*interp, app_meta["script"], *flags]
    if account != "primary":
        cmd += ["--config", f"config.{account}.json"]
    return cmd


def _review_cmd(app_meta: dict, account: str) -> list:
    """Review Names for one account, which only a receipt app has. It is
    kept out of ACTIONS, the table every app is sent, and is reached only
    through /api/review-names, which hands it what it would otherwise ask
    in a console (renaming.REVIEW_LIST_ENV, REVIEW_ANSWERS_ENV)."""
    if not app_meta.get("reviews_names"):
        raise HTTPException(400, "%s has no Review names. Only receipt providers do."
                            % app_meta.get("name", "This provider"))
    if account not in app_meta["accounts"]:
        raise HTTPException(400, "That account is no longer here. Reload the page.")
    return _command(app_meta, account, ["--review-names"])


def _run_env(meta: dict) -> dict:
    """The environment a run is launched with.

    On PaperPull Server the data anchor and the only import root are set
    here, and nowhere else. PAPERPULL_DATA_DIR points the core's data at
    the install's /data folder (AppSpec repoints project_dir to it), and
    PYTHONPATH is the trusted template folder alone, so under -P the
    shipped siblings import and nothing from /data does. The version goes
    to every run so a file it writes records the build that wrote it."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8",
               PAPERPULL_VERSION=VERSION)
    if server_mode.enabled():
        env["PAPERPULL_DATA_DIR"] = meta.get("dir", "")
        # A real server run always carries the template folder (discover_apps
        # sets it with runnable, and _start_run refuses a run without it), so
        # the import root is the trusted template and nothing else. The guard
        # is only for a hand-built meta in a test, which runs no real import.
        template_dir = meta.get("template_dir")
        if template_dir:
            env["PYTHONPATH"] = template_dir
    return env


@app.get("/api/run", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_run(app: str, account: str = "primary", action: str = "pilot",
            year: str = "", start: str = "", end: str = "",
            redownload: Optional[str] = None, confirmed: Optional[str] = None):
    # Download again is asked for in a POST body only. An address that
    # carries it is refused rather than run as an ordinary run, which would
    # skip everything already downloaded and look as if it had worked.
    if redownload is not None or confirmed is not None:
        raise HTTPException(400, "Download again is asked for in a POST body, "
                                 "never in an address.")
    return _start_run(app, account, action, _scope_flags(year, start, end))


@app.post("/api/run", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
async def api_run_body(request: Request):
    """The run GET /api/run starts, asked for with a JSON body instead.

    It is how the page asks to download again, since that is a box the
    person ticked and a question they agreed to, and both arrive as JSON
    true or false, never as text an address could carry. A body that is
    not JSON, holds anything more, or has a field of the wrong kind is
    refused before anything starts."""
    kind = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if kind != "application/json":
        raise HTTPException(415, "a run's body is JSON")
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    asked = _run_request(body)
    scope = _scope_flags(asked["year"], asked["start"], asked["end"])
    again = _redownload_ok(asked["action"], scope, asked["redownload"], asked["confirmed"])
    # In the threadpool, as FastAPI runs the GET handler, since finding the
    # apps reads every install's folder and would hold up every other
    # request on the event loop meanwhile.
    return await to_thread.run_sync(_start_run, asked["app"], asked["account"],
                                    asked["action"], scope, again)


# -- Review Names --------------------------------------------------------------
#
# Every receipt app asks, in a console, for a better name for each receipt it
# was unsure of (core renaming.review_names). The panel has no console, and
# PaperPull Server has none at all, so the panel asks in two steps instead.
# The first has the app write the receipts it would ask about to a file of
# the panel's own and rename nothing, and the page shows them. The second
# hands the app what the person typed, in a file of that run's own, and the
# app renames each receipt given a new name by the very rules a console
# review follows. The app reads where each file is from these two, the same
# names core renaming reads (gui/tests/test_review_names.py holds them alike).
REVIEW_LIST_ENV = "PAPERPULL_REVIEW_LIST"
REVIEW_ANSWERS_ENV = "PAPERPULL_REVIEW_ANSWERS"
HANDED = "review.json"
# A list longer than a person types in one go is refused, as are fields far
# longer than any receipt's. The app cuts a summary to its own limit.
REVIEW_MOST = 2000
REVIEW_FIELD_MOST = {"id": 4096, "number": 200, "summary": 1000}
REVIEW_LIST_SECONDS = 120


def _hand_over(text: str) -> Path:
    """A folder only this user can read, holding `text` for one run."""
    folder = Path(tempfile.mkdtemp(prefix="paperpull-review-"))
    try:
        (folder / HANDED).write_text(text, encoding="utf-8")
    except BaseException:
        _drop(folder)
        raise
    return folder


def _drop(folder) -> None:
    if folder is not None:
        shutil.rmtree(folder, ignore_errors=True)


def _review_body(body) -> dict:
    """What a Review Names request holds, each field checked for its kind."""
    if not isinstance(body, dict):
        raise HTTPException(400, "expected a JSON object")
    for key in ("app", "account"):
        if key in body and type(body[key]) is not str:
            raise HTTPException(400, "%s is text" % key)
    if not body.get("app"):
        raise HTTPException(400, "Review Names needs its app")
    return {"app": body["app"], "account": body.get("account") or "primary"}


def _review_answers(raw) -> list:
    """The new summaries a person typed, as a list of {id, number, summary},
    every field text. A blank summary keeps its name and is left out."""
    if not isinstance(raw, list):
        raise HTTPException(400, "answers is a list")
    if len(raw) > REVIEW_MOST:
        raise HTTPException(400, "at most %d answers at a time" % REVIEW_MOST)
    out = []
    for a in raw:
        if not isinstance(a, dict) or set(a) != set(REVIEW_FIELD_MOST):
            raise HTTPException(400, "each answer holds id, number and summary")
        for key, most in REVIEW_FIELD_MOST.items():
            if type(a[key]) is not str or len(a[key]) > most:
                raise HTTPException(400, "an answer's %s is text of at most %d characters"
                                    % (key, most))
        if a["id"] and a["summary"].strip():
            out.append({k: a[k] for k in REVIEW_FIELD_MOST})
    return out


def _review_list(app: str, account: str) -> dict:
    """The receipts the app would ask about, as it writes them, with what it
    said while finding them (rows it leaves out, and why)."""
    apps = discover_apps()
    if app not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    meta = apps[app]
    if server_mode.enabled() and not meta.get("runnable", True):
        raise HTTPException(409, "PaperPull does not recognize this provider's folder, "
                                 "so it cannot run it.")
    blocked = setup_needed(meta)
    if blocked:
        raise HTTPException(409, blocked.splitlines()[0] if blocked.strip() else "This provider is not set up yet.")
    cmd = _review_cmd(meta, account)
    folder = None
    try:
        try:
            folder = Path(tempfile.mkdtemp(prefix="paperpull-review-"))
        except OSError as e:
            raise HTTPException(500, "Review names had nowhere to list the receipts (%s)." % e)
        mark = run_result.new_mark()
        env = dict(_run_env(meta), **{REVIEW_LIST_ENV: str(folder / HANDED),
                                      run_result.MARK_ENV: mark})
        try:
            # A closed pipe, as a run has, so the app asks nothing. What it
            # says on stderr stays with the rest, so a crash says why.
            done = subprocess.run(cmd, cwd=meta["dir"], input="", stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                  errors="replace", env=env, timeout=REVIEW_LIST_SECONDS)
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "Review names took too long to list the receipts. "
                                "Try again.")
        except OSError as e:
            raise HTTPException(500, "Review names could not start (%s)." % e)
        said = [line.rstrip() for line in (done.stdout or "").splitlines()
                if line.strip() and run_result.parse(line, mark) is None]
        try:
            listed = json.loads((folder / HANDED).read_text(encoding="utf-8"))
            receipts = listed["receipts"]
            if not isinstance(receipts, list):
                raise ValueError("not a list")
        except (OSError, ValueError, KeyError, TypeError):
            raise HTTPException(500, " ".join(said[-3:]) or
                                "Review names listed nothing. Try again.")
        return {"receipts": receipts, "said": said}
    finally:
        _drop(folder)


async def _review_json(request: Request):
    """A Review Names request's body, which is JSON, as a run's is."""
    kind = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if kind != "application/json":
        raise HTTPException(415, "Review Names is asked for with a JSON body")
    try:
        return await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")


@app.post("/api/review-names", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
async def api_review_names(request: Request):
    """The receipts an app would ask a better name for. Renames nothing it
    names, but an app may write its own records while it reads them (Target
    mends an order's list of invoices), so the list counts as a run of that
    account, refused while one goes or a history is imported, and holding
    off both while it lists. Checked and claimed with nothing awaited
    between, as _start_run claims a run."""
    body = await _review_json(request)
    asked = _review_body(body)
    if set(body) - {"app", "account"}:
        raise HTTPException(400, "a Review Names list holds only app and account")
    app_name, account = asked["app"], asked["account"]
    if _UPDATE_RESTARTING:
        raise HTTPException(409, _RESTARTING_SAYS)
    if _IMPORTING.locked():
        raise HTTPException(409, "A history file is being imported. Review names once it "
                                 "has finished.")
    if (app_name, account) in _RUNS:
        raise HTTPException(409, "%s is running for this account. Review names once it has "
                                 "finished." % app_name)
    _RUNS[(app_name, account)] = {"action": "review_names_list",
                                  "started": datetime.now().isoformat(timespec="seconds")}
    _RUNNING.add(app_name)
    try:
        return await to_thread.run_sync(_review_list, app_name, account)
    finally:
        _RUNS.pop((app_name, account), None)
        if not any(a == app_name for a, _ in _RUNS):
            _RUNNING.discard(app_name)


@app.post("/api/review-names/apply", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
async def api_review_names_apply(request: Request):
    """Rename each receipt given a new summary, streamed as a run is."""
    body = await _review_json(request)
    asked = _review_body(body)
    if set(body) - {"app", "account", "answers"}:
        raise HTTPException(400, "Review Names holds only app, account and answers")
    answers = _review_answers(body.get("answers"))
    return await to_thread.run_sync(_start_run, asked["app"], asked["account"],
                                    "review_names", (), False,
                                    json.dumps({"answers": answers}))


# The runs that are the end of a visit to a provider. Try the newest few and
# Check what's there are usually followed by a run that needs the window.
CLOSE_WINDOW_AFTER = ("all", "resume")


def _closes_its_window(action, code, result) -> bool:
    """Whether a run has finished with its sign-in window. Only a run that
    went all the way: one that stopped leaves the window open, since the
    next thing the person needs is that page. Never on PaperPull Server,
    whose windows live on its own screen, and never with
    "close_signin_window": false in the settings. Which window, and whether
    it is safe to close now, is _close_sign_in_window's to say."""
    return (action in CLOSE_WINDOW_AFTER and code == 0 and isinstance(result, dict) and not result.get("stopped")
            and not server_mode.enabled() and _read_settings().get("close_signin_window") is not False)


def _port_is_only_its_own(meta: dict, account: str) -> bool:
    """Whether no other config under the root names this account's port, as
    paperpull_core.ports reads them. A browser on a port two configs name is
    the one a run of either attaches to and a sign-in of either joins, so
    it may be another account's, mid run or mid sign-in. False too when
    that cannot be read."""
    mod = _ports()
    if mod is None:
        return False
    try:
        return mod.key_of(_account_config(meta, account)) not in mod.findings(mod.installs_in(apps_root()))
    except Exception:
        return False


def _sign_in_port(meta: dict, account: str) -> Optional[int]:
    """The debugging port of the account's sign-in browser, or None."""
    try:
        return urllib.parse.urlsplit(str(_config_of(meta, account).get("cdp_url") or "")).port
    except ValueError:
        return None


# -- waiting for a sign-in ------------------------------------------------------
#
# Open sign-in window used to end with the person coming back here to press
# Get new. Once the window is open, the page asks here to be told when the
# person has signed in and the app's page is ready, and starts that run
# itself. The checks use the browser's own debugging port on this computer
# (core signin_watch).
#
# What to watch comes from the sign-in itself, kept here per account until the
# wait has used it. A wrong "signed in" costs one run, which finds nobody
# signed in and says so, and another wait needs another press of the button.
# Each sign-in's plan is its own. A sign-in starting drops the one before it,
# so a wait is only ever for the latest sign-in of its account, and only
# that wait's page starts a run, once.

# Long enough for a code by text or email, short enough that the panel does
# not go on watching a window nobody came back to.
SIGN_IN_WAIT_SECONDS = 600
SIGN_IN_LOOK_EVERY = 2.0
_SIGN_IN_PLANS: dict = {}


@app.get("/api/sign-in/wait", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_sign_in_wait(app: str, account: str = "primary"):
    """A stream that ends by saying how the wait for this account's sign-in
    came out, as signed_in, timed_out, no_window, cannot_check, run_started, replaced by
    another sign-in of the account since, or cannot_tell for a sign-in the
    panel has no way to watch."""
    apps = discover_apps()
    if app not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    if account not in apps[app]["accounts"]:
        raise HTTPException(400, "That account is no longer here. Reload the page.")
    meta = apps[app]
    key = (app, account)

    async def stream():
        from paperpull_core import signin_watch
        plan = _SIGN_IN_PLANS.get(key)
        port = await to_thread.run_sync(_sign_in_port, meta, account)
        # Not on PaperPull Server, whose sign-in is docked in the page. Nor
        # on a port another config names too, whose window may be another
        # account's sign-in, and whose run would then save that account's
        # documents as this one's.
        if server_mode.enabled() or plan is None or not port or \
                not await to_thread.run_sync(_port_is_only_its_own, meta, account):
            yield _event("cannot_tell", "ended")
            return
        ready_page = plan.get("ready")
        instruction = ready_page.get("instruction", "After signing in, open the documents page.") if ready_page else ""
        yield _event(instruction, "waiting")
        watch = signin_watch.Watch(plan, meta["python"])
        silent = 0
        deadline = time.monotonic() + SIGN_IN_WAIT_SECONDS
        while time.monotonic() < deadline:
            # Somebody pressed a run for this account, here or in another
            # tab, and it is that run's window now. The sign-in that opened
            # this wait may still be on its way out as it starts.
            if _RUNS.get(key, {}).get("action") not in (None, "login"):
                yield _event("run_started", "ended")
                return
            # Another sign-in of this account started since, in another tab
            # most often, and the run is for that one's page to start.
            if _SIGN_IN_PLANS.get(key) is not plan:
                yield _event("replaced", "ended")
                return
            if _ubuntu() and not await to_thread.run_sync(_ubuntu_cdp, meta, account, port):
                yield _event("no_window", "ended")
                return
            try:
                async with asyncio.timeout(deadline - time.monotonic()):
                    ready = await asyncio.to_thread(watch.poll, port)
            except TimeoutError:
                break
            except signin_watch.ReadyProbeFailed:
                yield _event("cannot_check", "ended")
                return
            if time.monotonic() >= deadline:
                break
            if ready is None:
                # The browser was closed. Asked again first, as a browser
                # busy starting a page can be slow to answer.
                silent += 1
                if silent >= 3:
                    yield _event("no_window", "ended")
                    return
            elif ready:
                # Taken with nothing awaited since it was asked, so of two
                # waits for one sign-in only one is told.
                if _SIGN_IN_PLANS.get(key) is not plan:
                    yield _event("replaced", "ended")
                    return
                if _RUNS.get(key, {}).get("action") not in (None, "login"):
                    yield _event("run_started", "ended")
                    return
                _SIGN_IN_PLANS.pop(key, None)
                yield _event("signed_in", "ended")
                return
            else:
                silent = 0
            # Said each look, so a page that went away, Stop waiting pressed
            # or the tab closed, ends this too, not ten minutes later.
            yield _event("", "waiting")
            await async_sleep(min(SIGN_IN_LOOK_EVERY, max(0, deadline - time.monotonic())))
        yield _event("timed_out", "ended")

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _close_sign_in_window(meta: dict, account: str) -> list:
    """Close the account's sign-in browser once its run is done, unless the
    person is in it, or its port is another account's too. Whatever goes
    wrong here leaves the window open and never the run's own end."""
    try:
        return _close_own_window(meta, account)
    except Exception:
        return []


def _close_own_window(meta: dict, account: str) -> list:
    cfg = _config_of(meta, account)
    port = _sign_in_port(meta, account)
    try:
        # As the browser was opened on it (browser._launch), "~" and all.
        profile = Path(server_mode.with_home(str(cfg.get("profile_dir") or "")))
    except (ValueError, RuntimeError):
        return []
    if not port or not str(profile) or str(profile) == ".":
        return []
    if not _port_is_only_its_own(meta, account):
        return []
    from paperpull_core import browser
    if not profile.is_absolute():
        profile = Path(meta["dir"]) / profile
    closed = browser.close_signin_browser(profile, port)
    if closed.get("in_use"):
        return ["Left the sign-in window open, since you are using it."]
    if not closed.get("closed"):
        return []
    return ["Closed the sign-in window, since this run finished."]


def _ubuntu_cdp(meta: dict, account: str, port: int):
    cfg = _config_of(meta, account)
    profile = cfg.get("profile_dir")
    if ubuntu.cdp_port(cfg.get("cdp_url")) != port or not isinstance(profile, str) or not profile:
        return None
    try:
        profile = Path(meta["dir"]) / Path(profile).expanduser()
        return ubuntu.cdp_session(_browser_core().brand_profile(profile, "chrome"), port)
    except (OSError, ValueError, RuntimeError):
        return None


_UBUNTU_WEB_RUNS = ("discover", "pilot", "resume", "all", "diagnose", "record")


def _ubuntu_run_problem(apps: dict, meta: dict, app: str, account: str, action: str) -> str:
    if action in _UBUNTU_WEB_RUNS + ("login",):
        if not ubuntu.chrome():
            return ubuntu.MISSING_CHROME
        port = ubuntu.cdp_port(_config_of(meta, account).get("cdp_url"))
        if not port:
            return ("This account needs a local sign-in port. Open Accounts to refresh its settings "
                    "and try again.")
        if not _port_is_only_its_own(meta, account):
            return ubuntu.OTHER_WINDOW
        if (action != "login" or _browser_core()._port_taken(str(port))) and not _ubuntu_cdp(meta, account, port):
            return ubuntu.OTHER_WINDOW
    if action in DOWNLOAD_ACTIONS:
        cfg = _config_of(meta, account)
        folder = cfg.get(DOCUMENTS_KEY) if DOCUMENTS_KEY in cfg else _documents_for(meta, account, _documents_root())
        if folder:
            problem = "PaperPull could not use the Documents folder. Choose a writable folder in Settings and try again."
            if _documents_problem(apps, app, account, folder) or cfg.get(DOCUMENTS_KEY) != folder:
                return problem
            try:
                Path(folder).mkdir(parents=True, exist_ok=True)
                if not _can_make_a_folder_in(Path(folder)):
                    return problem
            except OSError:
                return problem
    return ""


def _start_run(app: str, account: str, action: str, scope_flags, redownload=False,
               review: Optional[str] = None):
    """A run of one app for one account, streamed to the page. `review` is
    Review Names' new summaries as JSON, handed to the app in a file of this
    run's own that is gone once the run ends (_hand_over)."""
    apps = discover_apps()
    if app not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    meta = apps[app]

    if server_mode.enabled() and not meta.get("runnable", True):
        # Fail closed. The install does not map to exactly one provider the
        # image ships, so there is no trusted code to run for it, and the
        # server never falls back to code in the /data folder.
        detail = ("PaperPull does not recognize this provider's folder, so it "
                  "cannot run it. Its folder should hold exactly one provider "
                  "script, named as PaperPull's own are. Remove any extra "
                  "script, or add the provider again with Add a provider.")

        async def refuse_unmapped():
            for line in detail.splitlines():
                yield _event(line)
            # A run that did not start, said so (static/app.js finishRun),
            # never one that began and failed with a Continue offered.
            yield _event(" ".join(detail.split()), "refused")
            yield _event(1, "done")
        return StreamingResponse(refuse_unmapped(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    blocked = setup_needed(meta)
    if not blocked and review is None and action in DOWNLOAD_ACTIONS + MOVE_ACTIONS:
        # A run that saves or moves documents, for an account whose map
        # names a folder no documents folder may be (#201). The run itself
        # holds each entry to core's rules, and only the panel knows every
        # other account.
        try:
            blocked = _account_map_problem(apps, app, account)
        except Exception:
            blocked = ""
    cmd = (_review_cmd(meta, account) if review is not None
           else _build_cmd(meta, account, action, scope_flags, redownload))
    # The account's folder inside the one documents folder, for a provider or
    # person added since it was saved, written once the request is a run the
    # panel knows (an unknown action or account is refused just above) and
    # only while nothing below would refuse it, so a request that runs
    # nothing changes nothing. Asked again in the stream with nothing awaited,
    # so two tabs pressing at once may both get here, and both write the
    # same folder. Only before a download run, the one whose documents go
    # there. A Move or a Rename goes where the config says, which is where
    # the page says it goes, the account's own folder for one with no
    # setting.
    documents_said = []
    if review is None and action in DOWNLOAD_ACTIONS and not blocked \
            and not _IMPORTING.locked() and (app, account) not in _RUNS:
        try:
            documents_said = _documents_before_run(apps, app, account)
        except Exception as e:
            # Never the reason a run does not start. Its documents go where
            # its config already says.
            documents_said = ["Documents stay where they were, since the Documents folder "
                              "could not be applied (%s)." % type(e).__name__]

    if not blocked and _ubuntu():
        blocked = _ubuntu_run_problem(apps, meta, app, account, action)

    if blocked:
        # Said here rather than let the app start under an interpreter
        # that cannot import it. The page already carries a warning, and
        # a warning above the buttons is not what somebody reads when a
        # button has just produced a traceback.
        # A missing venv is a failure and is reported as one. Being in the
        # sample is not, so it does not get a red dot and an exit code, or
        # the first thing anyone tries there looks like a broken program.
        code = 0 if _SAMPLE is not None else 1

        async def refuse():
            for line in blocked.splitlines():
                yield _event(line)
            if code:
                yield _event(" ".join(blocked.split()), "refused")
            yield _event(code, "done")
        return StreamingResponse(refuse(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache",
                                          "X-Accel-Buffering": "no"})

    # Deliberately an *async* generator. With a plain sync one, Starlette wraps
    # it in iterate_in_threadpool, which never calls .close() on it - so the
    # cleanup below would never run and a closed tab left the downloader going.
    async def stream():
        yield _event("$ " + " ".join(cmd))
        for line in documents_said:
            yield _event(line)
        # On the server this sets PAPERPULL_DATA_DIR (the install's /data
        # folder) and PYTHONPATH (the trusted template folder), the two
        # things that keep code on the image side and data on the /data
        # side. On the desktop it only carries the version through.
        env = _run_env(meta)
        if _ubuntu() and action in _UBUNTU_WEB_RUNS:
            env["PAPERPULL_UBUNTU_CDP"] = "1"
        # This run's mark, which only its own result line carries, so a
        # line it printed from a name or a provider's text can never be
        # taken for its counts (run_result.parse).
        mark = run_result.new_mark()
        env[run_result.MARK_ENV] = mark
        # What an action tells the app beyond its flags, the Move's mark
        # (ACTIONS). Review Names carries its own below.
        if review is None:
            env.update(ACTIONS.get(action, {}).get("env", {}))
        # When the run began, so that only a list of new files this run
        # wrote is handed to the server's plug-ins afterwards.
        started = time.time()
        # Asked with nothing awaited before the run counts itself, so an
        # import cannot start in between (api_history_import).
        # A run that will not start says why as a refused event too, which
        # the page puts under "This run did not start" rather than read the
        # done code as a run that began and failed. The code stays 1, so a
        # queue still counts it as not done.
        if _UPDATE_RESTARTING or _IMPORTING.locked():
            why = (_RESTARTING_SAYS if _UPDATE_RESTARTING
                   else "A history file is being imported. Run this once it has finished.")
            yield _event(why)
            yield _event(why, "refused")
            yield _event(1, "done")
            return
        # One run per account. A second, from another tab, would put two
        # downloaders on one progress.json, one browser and one folder.
        # Checked and claimed with nothing awaited between, so two requests
        # cannot both get through.
        if (app, account) in _RUNS:
            why = ("%s is already running for this account, in another tab "
                   "or window. Wait for it to finish there." % app)
            yield _event(why)
            yield _event(why, "refused")
            yield _event(1, "done")
            return
        # Where the run's log goes, worked out before the run is claimed, so
        # nothing that can fail sits between the claim and the code that
        # lets it go. A folder that cannot be worked out keeps no log.
        try:
            root = _account_root(meta, account)
        except Exception:
            root = None
        _RUNS[(app, account)] = {"action": action,
                                 "started": datetime.now().isoformat(timespec="seconds")}
        recording = secrets.token_hex(8) if action == "record" else None
        if action == "login":
            # What to watch is this sign-in's from now, or nothing, and a
            # wait for an earlier one ends (api_sign_in_wait).
            _SIGN_IN_PLANS.pop((app, account), None)
        noted = False
        handed = None
        # What the run saved, read once its process has ended (below).
        saved = None
        private_names = meta.get("script_name") == "ottonova_docs.py"

        def note(code, result, closed=False):
            if root is None:
                return
            try:
                entry = {
                    "action": action, "account": account,
                    "started": _RUNS.get((app, account), {}).get("started", ""),
                    "ended": datetime.now().isoformat(timespec="seconds"),
                    "exit_code": code, "closed": closed, "result": result,
                    "scope": list(scope_flags), "redownload": bool(redownload), "saved": []}
                # Ottonova settlement filenames can carry medical billing
                # details. The live file list is still used for filing.
                if not private_names:
                    entry["saved"] = _saved_this_run(root, started) if saved is None else saved
                if _whole_clean_run(entry):
                    # The gaps a whole run that left nothing to take could
                    # not fill, which settles them on the home page
                    # (_settled). A run that left something, or a scan that
                    # fails, notes none, and the gaps keep counting.
                    try:
                        if _took_everything(meta, account, root, result):
                            entry["gaps_left"] = _gaps_left(root, meta)
                    except Exception:
                        pass
                _note_run(root, entry)
            except Exception:
                pass
        try:
            _RUNNING.add(app)
            if review is not None:
                handed = _hand_over(review)
                env[REVIEW_ANSWERS_ENV] = str(handed / HANDED)
            if recording is not None:
                _RUNS[(app, account)]["recording"] = recording
                env[RECORDING_ENV] = recording
            proc = _panel_child(
                cmd, cwd=meta["dir"],
                # No stdin. The panel cannot answer a prompt, so an app must
                # not be able to ask: inheriting this server's terminal makes
                # sys.stdin.isatty() true, and the app then asks "Whose
                # account is this?" on a first run and waits forever for input
                # nobody can give. Worse, input() writes its prompt without a
                # newline, so the line-reader below never yields it - the page
                # shows a run that started and then nothing at all.
                # With no stdin, input() raises EOFError, the apps report that
                # no interactive console is available, and the run ends. That
                # matches what the panel already promises: a run that needs an
                # answer ends rather than hanging.
                #
                # A PIPE that is closed straight away, not DEVNULL. On Windows
                # DEVNULL is the NUL device, which is a character device, so
                # sys.stdin.isatty() reports True. Every "is anyone there?"
                # check in the apps then passes, prints its prompt, and only
                # learns the truth when input() hits EOF, which left "Whose
                # account is this?" sitting in the panel output of every fresh
                # install. A closed pipe answers isatty() honestly, so those
                # checks skip the prompt entirely, and input() still gets EOF.
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                errors="replace", bufsize=1, env=env)
            # Closed at once. The child sees a pipe, so isatty() is False, and
            # any read reaches EOF immediately.
            try:
                proc.stdin.close()
            except OSError:
                pass
        except Exception as e:
            _drop(handed)
            _RUNS.pop((app, account), None)
            if not any(a == app for a, _ in _RUNS):
                _RUNNING.discard(app)
            yield _event("[failed to start] %s" % e)
            yield _event(1, "done")
            return
        # Closing the browser tab closes this generator. Without the finally
        # below, the downloader kept running unseen - still driving your
        # signed-in browser over CDP and still writing PDFs and progress.json -
        # with nothing on screen. Worse, believing it had stopped, you could
        # press Run again and put two runs on one progress.json, one CDP port
        # and one output folder. Stopping is safe: downloaded_ok is only set
        # after a document is saved, so a re-run resumes and re-fetches nothing.
        result = None
        read_all = False
        try:
            if recording is not None:
                # What the page's Stop sends back, so it can only end this run.
                yield _event(recording, "recording")
            while True:
                # readline blocks, so it goes to a worker thread rather than
                # stalling the event loop for every other request.
                line = await to_thread.run_sync(proc.stdout.readline)
                if not line:
                    read_all = True
                    break
                parsed = run_result.parse(line.rstrip("\r\n"), mark)
                plan = run_result.sign_in_plan(line.rstrip("\r\n"), mark)
                if parsed is not None:
                    result = parsed
                elif plan is not None:
                    # Kept for a sign-in alone. Any run that opens a window
                    # says it, and none shows it among its lines.
                    if action == "login":
                        _SIGN_IN_PLANS[(app, account)] = plan
                else:
                    yield _event(line.rstrip())
            code = await to_thread.run_sync(proc.wait)
            # What the run saved, from its new-this-run.txt, read as soon as
            # it has ended and before anything else runs for the account.
            # The move below is the app's own Rename, which wrote a list of
            # its own with nothing in it (#103), so a list read after it said
            # a run that saved 23 statements had saved nothing. Read once,
            # this is what the move takes, the page lists and the log keeps.
            saved = _saved_this_run(root, started) if root is not None else []
            # On PaperPull Server the plug-ins hear the run ended, the
            # Paperless copy among them, and what they say joins the output.
            if server_mode.enabled():
                said = await to_thread.run_sync(server_mode.after_run, meta, account,
                                                action, started, code, result)
                for told in said:
                    yield _event(told)
            # Then what a download run saved and checked moves to the
            # account's documents folder, if it has one (#102), after the
            # plug-ins have read each file where the run saved it.
            if action in DOWNLOAD_ACTIONS and root is not None:
                # The move is a Move applying its changes, so /api/finishing
                # names it while it goes and a quit of PaperPull.app waits.
                running = _RUNS.get((app, account))
                if running is not None:
                    running["moving"] = True
                try:
                    said = await to_thread.run_sync(_move_new_documents, meta, account, saved, env)
                finally:
                    if running is not None:
                        running.pop("moving", None)
                for told in said:
                    yield _event(told)
            if _closes_its_window(action, code, result) and not _ubuntu_install_message():
                for told in await to_thread.run_sync(_close_sign_in_window, meta, account):
                    yield _event(told)
            if result is not None:
                yield _event(json.dumps(result), "result")
            # The files this run saved, by name, for the page to list under
            # its one-line outcome. The log below keeps them for the home page.
            yield _event(json.dumps(saved), "saved")
            # Marked first. The note's thread finishes even when the page
            # goes meanwhile, so marking it after would note the run twice.
            noted = True
            await to_thread.run_sync(note, code, result)
            yield _event()
            yield _event(code, "done")
        finally:
            if not noted and (action in FINISHED_WHEN_LEFT or _ubuntu_install_message()) and proc.poll() is None:
                # A Rename or a Move applying its changes moves every file and
                # only then writes the ledgers, so stopped partway it would
                # leave files the index no longer names. It finishes on its
                # own, its output read and dropped, and the account stays
                # claimed until it has. After a package change the notice
                # asks people to close the tab, so downloads finish too.
                def finish():
                    try:
                        for _line in proc.stdout:
                            pass
                        note(proc.wait(), result)
                    finally:
                        _ubuntu_child_done(proc)
                        _RUNS.pop((app, account), None)
                        if not any(a == app for a, _ in _RUNS):
                            _RUNNING.discard(app)
                        if proc.stdout:
                            proc.stdout.close()
                        _drop(handed)
                threading.Thread(target=finish, daemon=True).start()
            else:
                if not noted:
                    # The page went away before the run was noted. A run that
                    # had already ended by itself, say while the Paperless copy
                    # ran, is noted with its own code, but only once its output
                    # was read to the end, or its counts were, since a code of
                    # 0 with the counts line still unread could hide a run that
                    # stopped. Any other is stopped by this, and its row says so.
                    ended = proc.poll() if (read_all or result is not None) else None
                    if ended is not None:
                        note(ended, result)
                    else:
                        note(None, result, True)
                _RUNS.pop((app, account), None)
                # Another person's run of the same app may still be going.
                if not any(a == app for a, _ in _RUNS):
                    _RUNNING.discard(app)
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        if _ubuntu():
                            proc.wait()
                _ubuntu_child_done(proc)
                if proc.stdout:
                    proc.stdout.close()
                _drop(handed)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})


# -- file names from a pattern (#50) ------------------------------------------
#
# The page that sets how files are named. The engine is paperpull_core.naming
# and the apps already build every name through it, so this only reads an
# app's records to preview with and writes the pattern into its config.
# Nothing here renames a file. That is Rename preview and Apply renames,
# which already ask the app what each file should be called.

_NAMING = None
SHARED_KEYS = {"receipts": "filename_pattern_receipts",
               "statements": "filename_pattern_statements"}
OWN_KEY = "filename_pattern"
# The kinds the page always offers a name for (#300). A provider that files
# others adds its own, from its records and the maps already saved.
USUAL_KINDS = ("Statement", "Tax Document", "Other Document", "Receipt", "Invoice")


def _naming():
    """paperpull_core.naming, from the core the panel ships beside, or
    None, in which case the page says it is unavailable and nothing else
    is affected."""
    global _NAMING
    if _NAMING is None:
        core = HERE.parent / "core"
        if (core / "paperpull_core" / "naming.py").is_file() and str(core) not in sys.path:
            sys.path.insert(0, str(core))
        try:
            from paperpull_core import naming as mod
            _NAMING = mod
        except Exception:
            _NAMING = False
    return _NAMING or None


def _storage_src(d: Path) -> str:
    try:
        return server_mode.read_text(d / "storage.py", errors="ignore")
    except (OSError, ValueError):
        return ""


def _naming_kind(d: Path) -> str:
    """From the app's own spec, the same kind storage uses to pick which
    pattern applies, so the page and a run never disagree."""
    k = _KIND_RE.search(_storage_src(d))
    return "receipts" if k and k.group(1) == "RECEIPT" else "statements"


def _provider_name(d: Path) -> str:
    m = _PROVIDER_RE.search(_storage_src(d))
    return m.group(1) if m else d.name


def _read_json(p: Path):
    """A JSON file of an install, read as a plain file of its own, never a
    pipe and on the server never through a link (server_mode.read_plain).
    None for anything else."""
    try:
        return json.loads(server_mode.read_text(p, "utf-8-sig"))
    except (OSError, ValueError):
        return None


def _config_files(d: Path) -> list:
    """Every account's config in an install, the first person's first, the
    ones _accounts lists. A copy of the example nobody filled in is not
    written to, since a pattern written into it would make it an account."""
    out = [d / "config.json"] if (d / "config.json").is_file() else []
    out += [p for p in sorted(d.glob("config.*.json")) if not _is_example(p)]
    return out


def _naming_output(d: Path) -> Optional[Path]:
    """The first person's output folder, where a run keeps its records and
    files, and None where it cannot be read. Read from the config, since
    it is not always the install."""
    if server_mode.enabled():
        # On the server the config is in the shared folder, so only a folder
        # inside the data folder is read, the way a run's own folder is found.
        try:
            return server_mode.output_root(d, "primary")
        except ValueError:
            return None
    cfg = _read_json(d / "config.json") or {}
    # The same default load_config gives an absent output_dir, and "~" read
    # as the home folder, as a run reads it.
    out = Path(server_mode.with_home(cfg.get("output_dir"))
               or (Path.home() / "Downloads" / _provider_name(d)))
    return out if out.is_absolute() else d / out


def _naming_records(d: Path) -> list:
    """The first person's records, for the preview and the fill rates."""
    out = _naming_output(d)
    if out is None:
        return []
    data = _read_json(out / "progress.json")
    if isinstance(data, dict):
        data = list(data.values())
    return [r for r in (data or []) if isinstance(r, dict)]


def _named_where(record: dict, out: Optional[Path], documents: str = "") -> str:
    """A saved file as the preview shows it, its name, and the folders a
    naming pattern filed it in before it (#101), "Chase/2026/2026-01-31
    Chase Statement.pdf", inside the folder its kind is filed in. Read
    from the record's own path without touching the disk, and the name
    alone for a path that is in a folder of neither the output folder nor
    the account's documents folder (#102)."""
    name = str(record.get("pdf_filename") or "")
    raw = record.get("pdf_path")
    if out is None or not isinstance(raw, str) or not raw.strip():
        return name
    path = Path(raw.strip())
    if not path.is_absolute():
        path = out / path
    # The deeper first, as a documents folder inside the output folder is.
    roots = sorted([out] + ([Path(documents)] if documents else []),
                   key=lambda p: len(str(p)), reverse=True)
    for root in roots:
        try:
            parts = path.relative_to(root).parts
        except ValueError:
            continue
        if len(parts) < 3 or parts[-1] != name or ".." in parts:
            return name
        return "/".join(parts[1:])
    return name


def _newest_saved(records, n=3):
    saved = [r for r in records if r.get("pdf_filename")]
    saved.sort(key=lambda r: str(r.get("date") or r.get("purchase_date") or ""),
               reverse=True)
    return saved[:n]


def _preview_record_kind(record, receipts):
    if receipts:
        return str(record.get("document_type") or "Receipt")
    return str(record.get("category") or record.get("document_type") or "")


def _naming_app(name: str) -> Path:
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    return Path(apps[name]["dir"])


# A key's value exactly as a config held it, for putting it back: a JSON
# value of any kind, or _ABSENT for a key the config did not have.
_ABSENT = object()
_RAW_UNSET = object()


def _write_config(cfg_path: Path, key: str, value: str, stamp: str,
                  why: str = "naming", keep_empty: bool = False, when=None,
                  raw=_RAW_UNSET) -> bool:
    """Set or clear one key, backed up first and written in one step, so a
    crash part way leaves the old file whole. The copy goes in
    Backups/<why>-<stamp>. With keep_empty an empty value is written as
    "", rather than the key taken out. `when` is asked of the config as it
    is read here, and nothing is written unless it says True, so a choice
    saved since the caller looked at the config is kept."""
    if not server_mode.own_file(cfg_path):
        return False
    # One write at a time (_CONFIG_WRITES), the config read inside it.
    with _CONFIG_WRITES:
        return _write_config_now(cfg_path, key, value, stamp, why, keep_empty, when, raw)


# Held while one config is read, copied and written, by every writer of an
# account's config in the panel. Two at once, a run filling in its documents
# folder in one tab and a save in another, each read the config before the
# other wrote it and took the same Backups folder, so one change was lost,
# and the copy kept was the other's change or, once the two tripped over
# one temporary file, no copy at all.
_CONFIG_WRITES = threading.Lock()


def _write_config_now(cfg_path: Path, key: str, value: str, stamp: str, why: str,
                      keep_empty: bool, when=None, raw=_RAW_UNSET) -> bool:
    current = _read_json(cfg_path)
    if not isinstance(current, dict):
        return False
    if when is not None and not when(current):
        return False
    if raw is not _RAW_UNSET:
        # Put back exactly as it was, whatever kind of value it was.
        if raw is _ABSENT:
            if key not in current:
                return False
            current.pop(key)
        else:
            if key in current and json.dumps(current[key]) == json.dumps(raw):
                return False
            current[key] = raw
    elif keep_empty and not value:
        if current.get(key) == "":
            return False
    elif (current.get(key) or "") == value:
        return False
    if raw is not _RAW_UNSET:
        pass
    elif value or keep_empty:
        current[key] = value
    else:
        current.pop(key, None)
    # A copy of its own, never one an earlier write in the same second kept.
    folder, n = cfg_path.parent / "Backups" / ("%s-%s" % (why, stamp)), 1
    while os.path.lexists(folder / cfg_path.name):
        n += 1
        folder = cfg_path.parent / "Backups" / ("%s-%s-%d" % (why, stamp, n))
    bak = folder / cfg_path.name
    was = [os.path.lexists(p) for p in (folder, folder.parent)]
    try:
        _make_folder(folder)
        _copy_file(cfg_path, bak)
        _replace_text(cfg_path, json.dumps(current, indent=2) + "\n")
    except OSError:
        # The config is as it was, so what was made for its copy goes again,
        # or a config that cannot be written would gain a copy each time it
        # is tried, as the documents folder is before a run. Not on
        # PaperPull Server, where a folder of the share may be a link by now
        # and nothing is ever taken away through one.
        if not server_mode.enabled():
            try:
                if os.path.lexists(bak):
                    # A copy of a read-only config is read-only too, and
                    # Windows will not delete a read-only file.
                    os.chmod(bak, stat.S_IREAD | stat.S_IWRITE)
                    bak.unlink()
                for made, there in zip((folder, folder.parent), was):
                    if there:
                        break
                    made.rmdir()
            except OSError:
                pass
        return False
    return True


@app.get("/api/naming", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_naming(app: str):
    naming = _naming()
    d = _naming_app(app)
    if naming is None:
        return {"available": False}
    kind = _naming_kind(d)
    cfg = _read_json(d / "config.json") or {}
    records = _naming_records(d)
    return {
        "available": True,
        "kind": kind,
        "provider": _provider_name(d),
        "fields": list(naming.FIELDS),
        "default": naming.DEFAULT_RECEIPTS,
        "shared": cfg.get(SHARED_KEYS[kind]) or "",
        "own": cfg.get(OWN_KEY) or "",
        "fill": naming.fill_rates(records, receipts=(kind == "receipts")),
        "kinds": _kinds_answer(naming, cfg, records, kind == "receipts"),
    }


def _kind_rows(raw) -> list:
    """A map of kind names as the page shows it, [[kind, name], ...], and
    [] for anything that is no map."""
    return [[k, v] for k, v in raw.items() if isinstance(v, str)] if isinstance(raw, dict) else []


def _kinds_answer(naming, cfg: dict, records, receipts: bool) -> dict:
    """The kind names the page edits (#300), the shared ones and this
    provider's own, and every kind to offer a name for, each once."""
    shared = _kind_rows(cfg.get(naming.SHARED_KIND_ALIASES_KEY))
    own = _kind_rows(cfg.get(naming.KIND_ALIASES_KEY))
    known: dict = {}
    for name in (list(USUAL_KINDS) + [_preview_record_kind(r, receipts) for r in records]
                 + [k for k, _ in shared + own]):
        if naming._kind_key(name):
            known.setdefault(naming._kind_key(name), " ".join(name.split()))
    return {"shared": shared, "own": own, "known": list(known.values())}


def _kinds_asked(naming, raw) -> tuple:
    """The kind names a request holds, those left blank taken out, and what
    is wrong with them, "" for a map every run takes. The entry is said by
    its kind, which is on the page beside it."""
    if not isinstance(raw, dict) or not all(isinstance(v, str) for v in raw.values()):
        raise HTTPException(400, "expected a name for each kind")
    asked = {k: v.strip() for k, v in raw.items() if v.strip()}
    _, entry, why = naming.read_kind_aliases(asked)
    if not why:
        return asked, ""
    said = list(asked)
    why = re.sub(r"\bentry (\d+)", lambda m: "the entry for " + said[int(m.group(1)) - 1], why)
    return asked, "The name for %s cannot be used, since %s." % (said[entry - 1], why)


def _kinds_key(naming, scope) -> str:
    if scope not in ("shared", "own"):
        raise HTTPException(400, "scope is shared or own")
    return naming.SHARED_KIND_ALIASES_KEY if scope == "shared" else naming.KIND_ALIASES_KEY


@app.post("/api/naming/preview", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
async def api_naming_preview(request: Request):
    body = await request.json()
    naming = _naming()
    d = _naming_app(str(body.get("app") or ""))
    if naming is None:
        raise HTTPException(503, "File naming is not available in this copy of PaperPull. Update PaperPull to get it.")
    pattern = str(body.get("pattern") or "").strip()
    if pattern == naming.DEFAULT_RECEIPTS:
        # Under the default a name is what the app built at the time,
        # which is the name already on disk.
        pattern = ""
    problem = naming.check(pattern) if pattern else None
    kind = _naming_kind(d)
    receipts = kind == "receipts"
    cfg = _read_json(d / "config.json") or {}
    aliases, refused = _aliases_of(naming, cfg)
    draft_refused = ""
    if body.get("kinds") is not None:
        # Kind names on the page and not saved yet, read where a save would
        # put them, so an own map still wins over shared ones being typed.
        key = _kinds_key(naming, body.get("kinds_scope"))
        asked, draft_refused = _kinds_asked(naming, body["kinds"])
        cfg = dict(cfg, **{key: asked})
    kinds, kinds_refused = _kinds_of(naming, cfg)
    refused = refused or draft_refused or kinds_refused
    # A map every run refuses renames nothing, so the names stay as they
    # are and the page says why, rather than show the site's names.
    problem = problem or refused or None
    provider = _provider_name(d)
    out = _naming_output(d)
    records = _naming_records(d)
    compare_kinds = bool(pattern and kinds and not problem)
    samples = _newest_saved(records, n=None if compare_kinds else 3)
    if compare_kinds:
        # Keep the usual three examples and show the newest of any kind
        # they miss, so an older kind can still be seen under this pattern.
        newest, samples = samples, samples[:3]
        seen = {naming._kind_key(_preview_record_kind(r, receipts)) for r in samples}
        for r in newest[3:]:
            key = naming._kind_key(_preview_record_kind(r, receipts))
            if key not in seen:
                samples.append(r)
                seen.add(key)
    names = []
    rendered_kinds = {}
    clash = False
    for r in samples:
        # With the folders a pattern filed it in, as the new name shows the
        # folders it would be filed in.
        current = _named_where(r, out, server_mode.with_home(cfg.get(DOCUMENTS_KEY)) if isinstance(
            cfg.get(DOCUMENTS_KEY), str) else "")
        # The default names no folder, so a file a pattern put in folders
        # goes back to the folder of its kind, under the name it has.
        new = current if pattern or refused else str(r.get("pdf_filename") or "")
        if not pattern and kinds and not problem and receipts:
            # Under the default a name is what the app built, which only a
            # kind_aliases name changes (#300), so only the kind word of the
            # stored name is replaced, its part marker, order number and every
            # other tail kept as they are.
            try:
                named = str(r.get("document_type") or "Receipt")
                alias = naming.kind_alias_of(named, kinds)
                stem, dot, ext = new.rpartition(".")
                if not dot:
                    stem, ext = new, ""
                hits = list(re.finditer(r"(?<!\w)%s(?!\w)" % re.escape(named), stem, re.I))
                if alias != named and hits:
                    h = hits[-1]
                    new = stem[:h.start()] + alias + stem[h.end():] + (dot + ext if dot else "")
            except Exception:
                new = current
        if pattern and not problem:
            try:
                from paperpull_core import renaming
                part = renaming._part_of({
                    "PDF Filename": str(r.get("pdf_filename") or ""),
                    "Order or Receipt Number": str(r.get("order_number") or "")})
                new = naming.preview(
                    pattern, r, provider=provider, owner=cfg.get("owner") or "",
                    receipts=receipts,
                    document_type=_preview_record_kind(r, receipts) if receipts else "",
                    aliases=aliases, part=part, **({"kinds": kinds} if kinds else {}))
            except Exception:
                new = current
            else:
                if compare_kinds:
                    key = naming._kind_key(_preview_record_kind(r, receipts))
                    first_kind = rendered_kinds.setdefault(new.lower(), key)
                    clash |= first_kind != key
        names.append({"current": current, "new": new})
    if clash:
        problem = "With this pattern, %s in the preview." % naming.KIND_NAMES_CLASH
    return {"problem": problem, "names": names}


@app.post("/api/naming/save",
          dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
async def api_naming_save(request: Request):
    """Write a pattern where it applies. "shared" goes into every install of
    this app's kind, every account's config, so all receipts apps or all
    statements apps name alike. "own" goes into this app's configs only
    and wins over the shared one. An empty pattern clears it, which is
    the default. Nothing is renamed."""
    body = await request.json()
    naming = _naming()
    d = _naming_app(str(body.get("app") or ""))
    if naming is None:
        raise HTTPException(503, "File naming is not available in this copy of PaperPull. Update PaperPull to get it.")
    scope = body.get("scope")
    if scope not in ("shared", "own"):
        raise HTTPException(400, "scope is shared or own")
    pattern = str(body.get("pattern") or "").strip()
    if pattern == naming.DEFAULT_RECEIPTS:
        pattern = ""
    if pattern:
        problem = naming.check(pattern)
        if problem:
            raise HTTPException(400, problem)
    kind = _naming_kind(d)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    found = discover_apps()
    if scope == "own":
        targets, key = {k: Path(a["dir"]) for k, a in found.items()
                        if Path(a["dir"]) == d}, OWN_KEY
    else:
        targets = {k: Path(a["dir"]) for k, a in found.items()
                   if _naming_kind(Path(a["dir"])) == kind}
        key = SHARED_KEYS[kind]
    written = 0
    changed = []
    for name, install in targets.items():
        wrote = sum(_write_config(cfg, key, pattern, stamp)
                    for cfg in _config_files(install))
        written += wrote
        # What the page offers to rename. An app with its own pattern is
        # not named by the shared one, so a shared change leaves its
        # files as they are.
        if wrote and not (scope == "shared" and
                          (_read_json(install / "config.json") or {}).get(OWN_KEY)):
            changed.append(name)
    return {"written": written, "installs": len(targets), "key": key,
            "changed": changed}


@app.post("/api/naming/kinds",
          dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
async def api_naming_kinds(request: Request):
    """Write the names {kind} writes (#300) where they apply, as a pattern
    is written. "shared" goes into every account's config of every
    provider, receipts and statements alike, since a kind is named once for
    all of them. "own" goes into this provider's configs only and wins over
    the shared ones. No names clears the map. Nothing is renamed."""
    body = await request.json()
    naming = _naming()
    d = _naming_app(str(body.get("app") or ""))
    if naming is None:
        raise HTTPException(503, "File naming is not available in this copy of PaperPull. Update PaperPull to get it.")
    scope = body.get("scope")
    key = _kinds_key(naming, scope)
    asked, problem = _kinds_asked(naming, body.get("kinds"))
    if problem:
        raise HTTPException(400, problem)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    targets = {k: Path(a["dir"]) for k, a in discover_apps().items()
               if scope == "shared" or Path(a["dir"]) == d}
    written = 0
    changed = []
    for name, install in targets.items():
        renames = False
        for cfg_path in _config_files(install):
            if not _write_config(cfg_path, key, "", stamp, raw=asked or _ABSENT):
                continue
            written += 1
            # An account with names of its own is not named by the shared
            # ones, so a shared change leaves its files as they are.
            own = (_read_json(cfg_path) or {}).get(naming.KIND_ALIASES_KEY)
            renames |= scope == "own" or own is None or own == {}
        if renames:
            changed.append(name)
    return {"written": written, "installs": len(targets), "key": key,
            "changed": changed}


# -- the documents folder (#102) ----------------------------------------------
#
# Each account can send the folders its documents are routed to, Statements,
# Tax Documents, Receipts and the rest, to a folder of its own, one a program
# such as Paperless may watch. Its records, Manual Review, Logs, Diagnostics
# and Backups stay in its own folder, so nothing half checked reaches a
# watched folder (core storage.Paths). Setting it moves nothing. Documents
# saved before stay where they are, still found, until the person moves
# them, which the app's own Rename does (ACTIONS).
#
# The page sets one documents folder for every account, kept in the panel's
# settings, and each account gets a folder of its own inside it, named as
# its own folder is beside the install: "<install>" for the first person and
# "<install> - <account>" for each other one. The panel writes that folder
# into each account's config as documents_dir, a copy of the config kept
# first, when the setting is saved, and before a run of one whose config
# names no documents folder yet, so a provider or person added later gets
# theirs too, and a run from a terminal finds the same folder the panel
# would use. A config that names one, its own folder included, is changed
# only when the person saves something on the page.

DOCUMENTS_KEY = "documents_dir"
# The one documents folder, in the panel's settings.
DOCUMENTS_ROOT_KEY = "documents_root"
# The folders that stay in an account's own folder whatever its documents
# folder says, as core storage keeps them (_KEPT_WITH_RECORDS).
KEPT_FOLDERS = ("Manual Review", "Logs", "Diagnostics", "Backups")
# Each documents folder an account's documents were moved to, in its folder.
DOCUMENTS_FOLDERS = "documents-folders.json"
# Those of them filed without kind folders (core storage.FLAT_DOCUMENTS_FOLDERS).
FLAT_DOCUMENTS_FOLDERS = "documents-folders-flat.json"
# What tells an app's Rename to move documents (core renaming.MOVE_DOCUMENTS_ENV).
MOVE_DOCUMENTS_ENV = "PAPERPULL_MOVE_DOCUMENTS"


def _account_config(meta: dict, account: str) -> Path:
    return Path(meta["dir"]) / ("config.json" if account == "primary"
                                else "config.%s.json" % account)


def _config_of(meta: dict, account: str) -> dict:
    """An account's config, or {} for one that is missing, is not JSON or
    holds something other than an object, a list or a number written by
    hand or left in the shared folder, so one such file stops nothing that
    reads the others."""
    cfg = _read_json(_account_config(meta, account))
    return cfg if isinstance(cfg, dict) else {}


def _documents_of(meta: dict, account: str) -> str:
    """The documents folder an account's config names, or "", with "~" read
    as the home folder, as a run reads it."""
    value = _config_of(meta, account).get(DOCUMENTS_KEY)
    return server_mode.with_home(value) if isinstance(value, str) else ""


# A documents folder for each of an account's accounts at one sign-in, by
# the account's name, written by hand in its config (core storage
# set_account_documents_dirs, #201).
ACCOUNT_DOCUMENTS_KEY = "account_documents_dirs"


def _map_folders(meta: dict, account: str) -> list:
    """The folders an account's account_documents_dirs names, as (the
    account's name, its folder) in the order the config has them, each a
    full path with "~" read as the home folder, as a run reads them. None
    when its config names no documents folder, since a run then uses no
    map. An entry that is no full path names no folder here either."""
    cfg = _config_of(meta, account)
    docs = cfg.get(DOCUMENTS_KEY)
    raw = cfg.get(ACCOUNT_DOCUMENTS_KEY)
    if not (isinstance(docs, str) and docs.strip()) or not isinstance(raw, dict):
        return []
    out = []
    for name, folder in raw.items():
        if not (isinstance(name, str) and name.strip() and isinstance(folder, str)):
            out.append((None, ""))
            continue
        folder = server_mode.with_home(folder.strip())
        out.append((_account_name(name),
                    os.path.normpath(folder) if Path(folder).is_absolute() else ""))
    return out


def _account_name(name: str) -> str:
    """An account's name as a run compares it with the map (core storage
    account_name), one Unicode form, no spaces around it."""
    import unicodedata
    return unicodedata.normalize("NFC", name.strip())


def _map_problem(apps: dict, app_name: str, account: str, folder: str):
    """Why a folder cannot be an account's documents folder because another
    account's account_documents_dirs names it, a folder inside it or one
    around it, or None. No two providers or people share one, and the
    account's own name in the map is never said."""
    for name, meta in apps.items():
        for other in meta.get("accounts", ()):
            if (name, other) == (app_name, account):
                continue
            for _, theirs in _map_folders(meta, other):
                if theirs and (_within(folder, theirs) or _within(theirs, folder)):
                    return ("That folder is a folder %s's account_documents_dirs names, is "
                            "inside one or holds one, and no two providers or people share "
                            "one. Choose a folder of their own." % _who(name, other))
    return None


def _account_map_problem(apps: dict, app_name: str, account: str) -> str:
    """Why a run of an account cannot start because its own
    account_documents_dirs names a folder no documents folder may be, or
    "". Each entry is judged as a folder saved on the page would be
    (_documents_problem), and may be no other provider's or person's
    documents folder, nor inside or around one, nor a folder another's map
    names. The entry is said by its place in the map, never by the
    account's name."""
    meta = apps.get(app_name)
    if meta is None:
        return ""
    for n, (name, folder) in enumerate(_map_folders(meta, account), 1):
        if name is None or not folder:
            # The run says why it does not use it (core storage).
            continue
        problem = _documents_problem(apps, app_name, account, folder)
        if not problem:
            for other_name, other in apps.items():
                for other_account in other.get("accounts", ()):
                    if (other_name, other_account) == (app_name, account):
                        continue
                    theirs = _documents_of(other, other_account)
                    if theirs and Path(theirs).is_absolute() and (
                            _within(folder, theirs) or _within(theirs, folder)):
                        problem = ("It is %s's documents folder, is inside it or holds it, "
                                   "and no two providers or people share one."
                                   % _who(other_name, other_account))
                        break
                if problem:
                    break
        if problem:
            return ("Entry %d of account_documents_dirs in the config of %s names a folder "
                    "that cannot hold its documents. %s Change it in the config, or take it "
                    "out, and run again." % (n, _who(app_name, account), problem))
    return ""


def _within(path, folder) -> bool:
    """Whether path is folder or inside it, where the links on the way to
    each lead."""
    try:
        where, home = Path(path).resolve(), Path(folder).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    if where == home or home in where.parents:
        return True
    # A Mac's disk most often tells names apart without case, as
    # _in_root_name has it, so "target receipts" can be the folder "Target
    # Receipts", and resolve() there keeps the spelling it was given.
    # Windows paths already compare so. Whether it is, the disk says.
    if sys.platform == "darwin":
        home_name = str(home).casefold()
        return any(str(step).casefold() == home_name and _one_folder(step, home)
                   for step in (where, *where.parents))
    return False


def _one_folder(spelled: Path, home: Path) -> bool:
    """Whether spelled, the path home in other letter case, is that folder
    on this disk. A Mac's disk can be formatted to tell case apart, and then
    the two are two folders. The nearest folder made of home's is asked. A
    disk without case finds it in either spelling, and finds a name not yet
    made in it as it finds the names already there. A disk that cannot say
    has the two taken as one, which refuses more than it has to."""
    try:
        made = home
        while not made.exists():
            if made.parent == made:
                return True
            made = made.parent
        above = len(home.parts) - len(made.parts)
        twin = spelled.parents[above - 1] if above else spelled
        if not (twin.exists() and os.path.samefile(twin, made)):
            return False
        if not above:
            return True
        # The first name in name order, so one folder always gets one answer.
        for name in sorted(os.listdir(made)):
            other = name.swapcase()
            if other != name and other.swapcase() == name:
                other = os.path.join(made, other)
                return os.path.exists(other) and os.path.samefile(other, os.path.join(made, name))
        return True
    except (OSError, ValueError, IndexError):
        return True


def _profiles_known(apps: dict) -> list:
    """Every browser profile the panel can name, each account's profile_dir
    and, on PaperPull Server, the profiles volume they are all kept on."""
    out = []
    if server_mode.enabled():
        out.append(Path(os.environ.get("PAPERPULL_PROFILES") or "/profiles"))
    for meta in apps.values():
        install = Path(meta["dir"])
        for account in meta["accounts"]:
            profile = _config_of(meta, account).get("profile_dir")
            if isinstance(profile, str) and profile.strip():
                path = Path(server_mode.with_home(profile.strip()))
                out.extend(_with_brand_folders(path if path.is_absolute() else install / path))
    return out


def _with_brand_folders(profile: Path) -> list:
    """A profile folder and each one beside it that a fallback browser or a
    brand named in the "browser" setting opens on (#222), all of them
    signed in."""
    from paperpull_core import browser
    try:
        return [profile] + browser.profile_folders(profile)[1:]
    except (OSError, RuntimeError, ValueError):
        return [profile]


def _documents_problem(apps: dict, app_name: str, account: str, folder: str):
    """Why a folder cannot be an account's documents folder, or None. It has
    to be a full path, never a browser profile or inside or around one,
    never a folder holding a provider's own folder, and never inside the
    folder another account keeps its records in. On PaperPull Server it has
    to be inside the data folder, where its links lead."""
    # A run refuses a config naming such a folder (core load_config), since
    # it prints its folders, so the panel never saves one.
    if not run_result.on_one_line(folder):
        return ("A folder's path has to be one line of plain text, with no line break "
                "or other control character in it.")
    if not Path(folder).is_absolute():
        return "Give the folder's full path, starting with a drive letter or a /."
    target = Path(os.path.normpath(folder))
    if server_mode.enabled() and not server_mode.inside_data(target):
        return ("On PaperPull Server documents are kept inside the data folder, %s. "
                "Choose a folder in it." % server_mode.data_root())
    for profile in _profiles_known(apps):
        if _within(target, profile) or _within(profile, target):
            return ("That folder is a browser profile, is inside one or holds one, and "
                    "documents are never kept with a signed-in browser. Choose a folder "
                    "of their own.")
    if app_name:
        # One account's folder, never one another's map names (#201). The
        # one documents folder holds every account's folder, and each of
        # those is judged on its own (_in_root_problem).
        problem = _map_problem(apps, app_name, account, str(target))
        if problem:
            return problem
    for name, meta in apps.items():
        if _within(meta["dir"], target):
            return ("That folder holds %s's own folder, with its settings and download history. "
                    "Choose a folder of their own." % name)
        for other in meta["accounts"]:
            try:
                root = _account_root(meta, other)
            except ValueError:
                continue
            who = name if other == "primary" else "%s, %s" % (name, other)
            # Around any account's own folder, this one's included, its
            # records and Manual Review would sit in the watched folder.
            if _within(root, target):
                return ("That folder holds the folder %s keeps its download history and "
                        "Manual Review in. Choose a folder of their own." % who)
            if (name, other) != (app_name, account) and _within(target, root):
                return ("That folder is inside the folder %s keeps its download history in. "
                        "Choose a folder of its own." % who)
            if (name, other) == (app_name, account) and _within(target, root):
                # Inside its own folder it may be, but not where a document
                # that failed its check or a run's own records are kept, in
                # any letter case, as a run tells them (core storage
                # _in_a_kept_folder). The folder in it is counted, not
                # matched, since on a Mac its spelling can be another.
                try:
                    first = target.resolve().parts[len(root.resolve().parts):][:1]
                except (ValueError, OSError, RuntimeError):
                    first = ()
                kept = {f.casefold() for f in KEPT_FOLDERS}
                if first and (first[0].casefold() in kept or first[0].startswith(".")):
                    return ("That folder is inside %s, where documents that failed their "
                            "check or a run's own logs and backups are kept. Choose a folder of their "
                            "own." % first[0])
    return None


@lru_cache(maxsize=1)
def _ubuntu_documents_default() -> str:
    return str(ubuntu.documents())


def _documents_root(settings: Optional[dict] = None) -> str:
    """The effective Documents folder, including the Ubuntu default."""
    value = (_read_settings() if settings is None else settings).get(DOCUMENTS_ROOT_KEY)
    if value is None and _ubuntu():
        return _ubuntu_documents_default()
    return value if isinstance(value, str) else ""


def _documents_for(meta: dict, account: str, root: str) -> str:
    """The folder an account's documents go to inside the one documents
    folder, named as its own folder is beside the install, or "" when no
    documents folder is set."""
    if not root:
        return ""
    name = meta["name"] if account == "primary" else "%s - %s" % (meta["name"], account)
    return os.path.normpath(os.path.join(root, name))


def _follows_root(meta: dict, account: str, root: str) -> bool:
    """Whether an account's documents folder follows the one documents
    folder, its config naming none or the folder the root gives it. Any
    other value, "" for its own folder included, is one set for it alone."""
    return _follows(_config_of(meta, account), meta, account, root)


def _follows(cfg: dict, meta: dict, account: str, root: str) -> bool:
    """_follows_root of a config already read."""
    if DOCUMENTS_KEY not in cfg:
        return True
    value = server_mode.with_home(cfg[DOCUMENTS_KEY])
    return bool(root) and isinstance(value, str) and value != "" and \
        os.path.normpath(value) == _documents_for(meta, account, root)


def _documents_counts(apps: dict, root: str) -> tuple[int, list]:
    """How many configured accounts follow the one documents folder, and
    each that keeps a folder of its own instead, by the name the page gives
    it and the folder its config names, "" for the folder its records are
    in. Those are what Use it for every provider replaces, so the page
    lists them before it is pressed."""
    following, own = 0, []
    if not root:
        return 0, []
    for name, meta in apps.items():
        for account in meta.get("accounts", ()):
            cfg_path = _account_config(meta, account)
            if not cfg_path.is_file():
                continue
            if _follows_root(meta, account, root):
                following += 1
            else:
                own.append({"who": _who(name, account), "folder": _documents_of(meta, account)})
    return following, own


def _documents_root_problem(apps: dict, root: str, force: bool = False):
    """Why a folder cannot be the one documents folder, or None. The folder
    itself is judged as an account's would be, belonging to no account, so
    it never holds or sits inside a provider's folder, an account's records
    or a browser profile, and so is the folder of every account that
    follows it."""
    problem = _documents_problem(apps, "", "", root)
    if problem:
        return problem
    old = _documents_root()
    # A folder set for one person alone is kept, unless every provider is
    # given its folder in it, and may not hold this one.
    held = None if force else _root_held_by(apps, root, old)
    if held:
        return ("%s has a folder of their own, %s, that holds that folder, so every provider's "
                "folder would be inside theirs. Choose another folder for them first."
                % held)
    for name, meta in apps.items():
        for account in meta.get("accounts", ()):
            if not force and not _follows_root(meta, account, old):
                continue
            problem = _in_root_problem(apps, name, account, root)
            if problem:
                return "%s would get %s inside it. %s" % (
                    _who(name, account), _documents_for(meta, account, root), problem)
    return None


def _in_root_name(name: str) -> str:
    """A folder's name as Windows and macOS tell names apart, which is
    without case and without the dots and spaces Windows takes off its end."""
    return name.rstrip(" .").casefold()


def _in_root_problem(apps: dict, app_name: str, account: str, root: str):
    """Why an account cannot have its folder inside the one documents
    folder, or None. It has to be one folder in it, named for the account
    alone, which no other provider or person would get as well, and to pass
    as any documents folder does (_documents_problem). An install or a
    config named for another's folder, "Chase Statements - spouse" beside
    Chase Statements' second person, would put two people's documents in
    one folder."""
    meta = apps[app_name]
    want = _documents_for(meta, account, root)
    name = meta["name"] if account == "primary" else "%s - %s" % (meta["name"], account)
    if Path(want).name != name or Path(want).parent != Path(os.path.normpath(root)):
        return "That is not one folder inside it, as each provider's and person's has to be."
    for other_name, other in apps.items():
        for other_account in other.get("accounts", ()):
            if (other_name, other_account) == (app_name, account):
                continue
            theirs = Path(_documents_for(other, other_account, root)).name
            if _in_root_name(theirs) == _in_root_name(name):
                return ("%s would get that same folder, and no two providers or people share "
                        "one." % _who(other_name, other_account))
            # A folder set for another alone, before the one documents
            # folder was, that is this folder or inside it.
            own = _documents_of(other, other_account)
            if own and Path(own).is_absolute() and _within(own, want):
                return ("%s has that folder, or one inside it, as a folder of their own. Choose "
                        "another folder for them first." % _who(other_name, other_account))
    return _documents_problem(apps, app_name, account, want)


def _root_held_by(apps: dict, root: str, followed: str, skip=None):
    """The first account that keeps a folder of its own holding the one
    documents folder `root`, or that is it, as (the name the page gives it,
    that folder), or None. An account following `followed`, the documents
    folder in force until now, has none of its own, and `skip` is an (app,
    account) whose folder is about to be replaced. Every account following
    the root would have its documents inside that one person's folder."""
    for name, meta in apps.items():
        for account in meta.get("accounts", ()):
            if (name, account) == skip or not _account_config(meta, account).is_file() \
                    or _follows_root(meta, account, followed):
                continue
            own = _documents_of(meta, account)
            if own and Path(own).is_absolute() and _within(root, own):
                return _who(name, account), own
    return None


def _root_held_problem(apps: dict, root: str, skip=None):
    """Why no account may follow the one documents folder, set as it is,
    into a folder in it, or None (_root_held_by)."""
    held = _root_held_by(apps, root, root, skip=skip)
    if held:
        return ("%s has a folder of their own, %s, that holds the Documents folder. "
                "Choose another folder for them first." % held)
    return None


def _own_in_root_problem(apps: dict, app_name: str, account: str, folder: str, root: str):
    """Why a folder set for one account alone cannot be used while the one
    documents folder is set, or None. It may not be that folder itself,
    where every provider's folder is, nor another provider's or person's
    folder inside it, or a folder inside that one."""
    if not root:
        return None
    if _within(folder, root) and _within(root, folder):
        return ("That is the Documents folder itself. Use the Documents folder gives "
                "this one its folder inside it, or choose another folder.")
    if _within(root, folder):
        return ("That folder holds the Documents folder, so every account's folder "
                "would be inside it. Choose another folder.")
    for other_name, other in apps.items():
        for other_account in other.get("accounts", ()):
            if (other_name, other_account) != (app_name, account) and \
                    _within(folder, _documents_for(other, other_account, root)):
                return ("That folder is %s's folder inside the Documents folder, or "
                        "inside it. Choose a folder of their own."
                        % _who(other_name, other_account))
    return None


def _sync_documents(apps: dict, old: str, only=None, force: bool = False,
                    missed: Optional[list] = None) -> int:
    """Give each account that follows the one documents folder, `old` being
    the root it followed until now, its folder inside the root set now,
    clearing it when none is set, and return how many configs changed. An
    account with a folder of its own, or no config yet, is passed by,
    unless `force` is True to apply the root to every account.
    `only` is an (app, account) to write that one alone, as a run does
    before it starts. One whose folder in the root is refused, a provider
    installed inside the documents folder since it was saved for instance,
    keeps what its config says. Each whose config should have changed and
    could not be written is put in `missed`, by the name the page gives it."""
    root = _documents_root()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    written = 0
    for name, meta in apps.items():
        for account in meta.get("accounts", ()):
            if only is not None and (name, account) != only:
                continue
            cfg_path = _account_config(meta, account)
            if not cfg_path.is_file():
                continue
            if not force and not _follows_root(meta, account, old):
                continue
            want = _documents_for(meta, account, root)
            if want and _in_root_problem(apps, name, account, root):
                continue
            # Asked again of the config as it is written, so a folder of
            # their own saved in another tab since is kept.
            still = None if force else (
                lambda cfg, meta=meta, account=account: _follows(cfg, meta, account, old))
            if _write_config(cfg_path, DOCUMENTS_KEY, want, stamp, why="documents", when=still):
                written += 1
                continue
            if not force and not _follows_root(meta, account, old):
                continue
            # Nothing to change, or a config that could not be read or written.
            now = _read_json(cfg_path)
            if missed is not None and not (isinstance(now, dict)
                                           and (now.get(DOCUMENTS_KEY) or "") == want):
                missed.append(_who(name, account))
    return written


def _who(app_name: str, account: str) -> str:
    """A provider and person as the page names them."""
    return app_name if account == "primary" else "%s, %s" % (app_name, account)


def _documents_before_run(apps: dict, app_name: str, account: str) -> list:
    """Before a run, give an account whose config names no documents folder
    at all, a provider or person added since the one documents folder was
    saved, its folder inside it, and return what the run's output says of
    that. A config naming any documents folder, "" for its own folder
    included, is never changed here, so a folder somebody chose stays
    theirs. Nothing when no documents folder is set."""
    root = _documents_root()
    meta = apps.get(app_name)
    if not root or meta is None:
        return []
    cfg = _read_json(_account_config(meta, account))
    if not isinstance(cfg, dict) or DOCUMENTS_KEY in cfg:
        return []
    want = _documents_for(meta, account, root)
    problem = _in_root_problem(apps, app_name, account, root) or _root_held_problem(apps, root)
    if problem:
        if _ubuntu():
            return []
        return ["Documents stay where they were. %s would get %s inside the Documents "
                "folder. %s" % (_who(app_name, account), want, problem)]
    missed = []
    if _sync_documents(apps, root, only=(app_name, account), missed=missed):
        if _ubuntu():
            return []
        return ["Documents go to %s from this run on, inside the Documents folder "
                "set in Settings." % want]
    if missed:
        return ["Documents stay where they were. %s would get %s inside the Documents "
                "folder, and its config could not be written." % (missed[0], want)]
    return []


def _documents_roots(root: Path) -> list:
    """Each documents folder an account's documents were moved to, as the
    Move wrote them down in its folder (core storage.Paths.documents_roots)."""
    listed = _read_json(root / DOCUMENTS_FOLDERS)
    return [Path(p) for p in (listed if isinstance(listed, list) else ())
            if isinstance(p, str) and Path(p).is_absolute()]


def _file_key_of(raw: str, root: Path) -> str:
    path = Path(raw.strip())
    path = path if path.is_absolute() else root / path
    return os.path.normcase(os.path.abspath(str(path)))


def _indexed_files(root: Path):
    """Each file an account's index names, by its index of documents or of
    receipts in its folder, or None when it has no index there. Each row is
    read as the app wrote it, the quote it puts before a value that starts
    like a formula taken off again (paperpull_core.sheets)."""
    _naming()          # the core beside the panel, on the path
    try:
        from paperpull_core.sheets import read_stored_row
    except ImportError:
        return None
    found = None
    for index in sorted(root.glob("* Index.csv")):
        try:
            text = server_mode.read_text(index, "utf-8-sig")
            rows = [read_stored_row(r) for r in csv.DictReader(io.StringIO(text, newline=""))]
        except (OSError, ValueError, csv.Error):
            continue
        found = found if found is not None else set()
        found |= {_file_key_of(r["PDF Full Path"], root) for r in rows
                  if isinstance(r.get("PDF Full Path"), str) and r["PDF Full Path"].strip()}
    return found


# What the Move takes, the core's renaming.VALID_DOC_EXTS.
DOCUMENT_ENDINGS = (".pdf", ".xls", ".xlsx", ".csv")


def _kind_folder_names(d: Path) -> list:
    """The folders of a kind an app files documents in, by name, read from
    its own storage.py without running it, every Folder its AppSpec declares
    but those kept with the records. A name may be a constant of the file,
    as Apple's and Uber's are. Empty when the file cannot be read."""
    try:
        tree = ast.parse(_storage_src(d))
    except (SyntaxError, ValueError):
        return []
    consts = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            consts[node.targets[0].id] = node.value.value
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Folder"
                and len(node.args) >= 2):
            continue
        arg = node.args[1]
        name = (arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                else consts.get(arg.id) if isinstance(arg, ast.Name) else None)
        if name and name not in KEPT_FOLDERS:
            found.append(((node.lineno, node.col_offset), name))
    return [name for _, name in sorted(found)]


def _kind_folders_of(meta: dict, account: str) -> bool:
    """Whether an account's documents are filed in a folder of their kind
    in its documents folder, true unless its config says "kind_folders":
    false, the one value a run takes for it (core storage.set_kind_folders,
    #201)."""
    return _config_of(meta, account).get("kind_folders", True) is not False


def _aliases_of(naming, cfg: dict) -> tuple:
    """The names a config's account_aliases gives its accounts' files, as a
    run takes them (core naming.read_account_aliases, #281), so a preview
    and the folder a document belongs in are the ones a run names, and
    what the page says of a map every saving run refuses, "" for one it
    takes. The entry is said by its place, never by a name. ({}, "") for a
    core from before it."""
    read = getattr(naming, "read_account_aliases", None)
    if read is None or not isinstance(cfg, dict):
        return {}, ""
    try:
        aliases, entry, why = read(cfg.get(getattr(naming, "ALIASES_KEY", "account_aliases")))
    except Exception:
        return {}, ""
    if not why:
        return aliases, ""
    which = ("Entry %d of account_aliases" % entry) if entry else "account_aliases"
    return {}, (ALIASES_REFUSED % (which, why))


def _kinds_of(naming, cfg: dict) -> tuple:
    """The names a config's kind_aliases, or with none of its own its
    shared_kind_aliases, gives the kinds {kind} renders, as a run takes
    them (core naming.kind_aliases_of and read_kind_aliases, #300), and
    what the page says of a map every saving run refuses, "" for one it
    takes. ({}, "") for a core from before it."""
    if getattr(naming, "kind_aliases_of", None) is None or not isinstance(cfg, dict):
        return {}, ""
    try:
        key, raw = naming.kind_aliases_of(cfg)
        kinds, entry, why = naming.read_kind_aliases(raw)
    except Exception:
        return {}, ""
    if not why:
        return kinds, ""
    which = ("Entry %d of %s" % (entry, key)) if entry else key
    return {}, (ALIASES_REFUSED % (which, why))


# What the File names and Documents pages say of an account_aliases map a
# run refuses (core storage.set_account_aliases).
ALIASES_REFUSED = ("%s in this config.json cannot be used, since %s. Every run that saves or "
                   "moves documents stops until it is changed in config.json, and nothing is "
                   "renamed or moved before then.")


def _pattern_folder(meta: dict, account: str, record: dict) -> Optional[str]:
    """The folders the account's file naming pattern files a record's
    document in, "Online" or "2026/Checking 1111", as a run builds them
    (naming.preview, as the File names page shows them), "" for none, or
    None when that cannot be told. Without kind folders (#201) a pattern's
    folder can be named like a folder of a kind, {type} Online say, and a
    document in it is where it belongs."""
    naming = _naming()
    if naming is None:
        return None
    d = Path(meta["dir"])
    cfg = _config_of(meta, account)
    kind = _naming_kind(d)
    pattern = ""
    for key in ("filename_pattern", "filename_pattern_" + kind):
        value = cfg.get(key)
        if isinstance(value, str) and value.strip():
            pattern = value.strip()
            break
    if not pattern or naming.check(pattern):
        return ""
    aliases, refused = _aliases_of(naming, cfg)
    kinds, kinds_refused = _kinds_of(naming, cfg)
    if refused or kinds_refused:
        # Where a run would file it cannot be told while every run stops.
        return None
    try:
        named = naming.preview(
            pattern, record, provider=_provider_name(d), owner=cfg.get("owner") or "",
            receipts=(kind == "receipts"),
            document_type=(str(record.get("document_type") or "Receipt")
                           if kind == "receipts" else ""),
            aliases=aliases, **({"kinds": kinds} if kinds else {}))
    except Exception:
        return None
    return named.rpartition("/")[0]


def _documents_left(meta: dict, account: str) -> int:
    """How many documents are counted left to move (_documents_left_and_unknown)."""
    return _documents_left_and_unknown(meta, account)[0]


def _documents_left_and_unknown(meta: dict, account: str) -> tuple:
    """(how many, whether more may be left that is not counted). The count is
    how many documents an account's records name that are saved and
    checked, and are in a folder of their kind in its own folder or in a
    documents folder it used before, and so not yet in its documents folder,
    as the Move would count them. Read from its progress.json, each file
    counted once and only while it is there, never one in Manual Review.

    Without kind folders (#201) a document in a folder of its kind in the
    documents folder itself is not where it belongs either, and the Move
    brings it out, so it is counted too.

    When the output folder or a documents folder used before lies inside the
    documents folder (a folder changed to its parent, #281), what the Move
    takes from it depends on links, on which folder of a kind holds a file
    and on the pattern, which only the Move's own plan tells. A saved and
    checked file there is not counted, and the second answer is True, so the
    page offers Preview, whose plan is the truth, without a count."""
    maybe = False
    try:
        root = _account_root(meta, account)
        home = root.resolve()
        docs = _documents_of(meta, account)
        here = Path(docs).resolve() if docs else home
        roots = [home] + [r.resolve() for r in _documents_roots(root)]
    except (ValueError, OSError, RuntimeError):
        return 0, False
    # The folders of a kind in the documents folder a Move empties, when it
    # is a folder of the account's own and is filed without them.
    kinds = set()
    if docs and here != home and meta.get("dir") and not _kind_folders_of(meta, account):
        kinds = {os.path.normcase(n) for n in _kind_folder_names(Path(meta["dir"]))}
    flat_roots = set()
    if kinds:
        listed = _read_json(root / FLAT_DOCUMENTS_FOLDERS)
        for p in listed if isinstance(listed, list) else ():
            if isinstance(p, str) and Path(p).is_absolute():
                try:
                    flat_roots.add(Path(p).resolve())
                except (OSError, RuntimeError, ValueError):
                    pass
    data = _read_json(root / "progress.json")
    indexed = _indexed_files(root)
    # Where each account the map names goes (#201), the documents folder
    # for every other one, as the Move takes them. Read from the config
    # only for an install the panel knows by its folder, as the kind
    # folders above are, so a count asked with no folder counts as before.
    mapped = {}
    for account_name, folder in (_map_folders(meta, account) if meta.get("dir") else ()):
        if account_name and folder:
            try:
                mapped[account_name] = Path(folder).resolve()
            except (OSError, RuntimeError, ValueError):
                continue
    seen = set()
    for rec in data.values() if isinstance(data, dict) else ():
        if not isinstance(rec, dict) or not (
                rec.get("downloaded_ok") is True or rec.get("state") in ("Completed",
                                                                        "PDF Verified")):
            continue
        # The Move takes a file an index row names, and each other invoice
        # of an order split into several.
        main = rec.get("pdf_path")
        if indexed is not None and isinstance(main, str) and \
                _file_key_of(main, root) not in indexed:
            main = None
        invoices = rec.get("invoices")
        files = [main] + [e.get("file") for e in (invoices if isinstance(invoices, list) else ())
                          if isinstance(e, dict) and e.get("kept", True)]
        for raw in files:
            if not isinstance(raw, str) or not raw.strip().lower().endswith(DOCUMENT_ENDINGS):
                continue
            path = Path(raw.strip())
            path = path if path.is_absolute() else root / path
            # is_file() raises on Python 3.12 for a file in a folder the
            # panel may not search, which failed the Documents settings with
            # a 500 (a bug hunt of 2026-11-14). Such a file is not counted.
            try:
                where = path.resolve()
                plain = where.is_file()
            except (OSError, RuntimeError, ValueError):
                continue
            if not plain:
                continue
            owner = rec.get("account")
            belongs = mapped.get(_account_name(owner), here) if isinstance(owner, str) else here
            if any(top != belongs and top in where.parents and belongs in top.parents
                   and not (top == home and where.relative_to(top).parts[0] in KEPT_FOLDERS)
                   for top in roots):
                maybe = True
                continue
            if belongs in where.parents:
                parts = where.relative_to(belongs).parts
                if len(parts) >= 2 and os.path.normcase(parts[0]) in kinds:
                    # Not one a pattern's folder of that name holds, where
                    # the Move leaves it (core renaming, review of #217).
                    folder = _pattern_folder(meta, account, rec)
                    if folder is None or os.path.normcase(folder.replace("\\", "/")) != \
                            os.path.normcase("/".join(parts[:-1])):
                        seen.add(os.path.normcase(str(where)))
                continue
            for top in roots:
                if top == belongs or top not in where.parents:
                    continue
                parts = where.relative_to(top).parts
                # An earlier documents folder filed without kind folders
                # moves as a whole while the account still files so.
                least = 1 if kinds and top in flat_roots else 2
                if len(parts) >= least and not (top == home and parts[0] in KEPT_FOLDERS):
                    seen.add(os.path.normcase(str(where)))
                break
    return len(seen), maybe


def _move_new_documents(meta: dict, account: str, saved: list, env: dict) -> list:
    """Once a download run has ended, move what it saved and checked into the
    account's documents folder, through the app's own Rename told to move
    the documents its run listed in new-this-run.txt alone (#102). Nothing
    for an account with no documents folder, or a run that listed nothing
    since it started (`saved`, the list the page shows). The lines to show
    beneath the run's own."""
    if not _documents_of(meta, account):
        return []
    if not saved:
        return []
    cmd = _command(meta, account, ["--rename", "--apply"])
    mark = run_result.new_mark()
    move_env = dict(env, **{MOVE_DOCUMENTS_ENV: "new", run_result.MARK_ENV: mark})
    if _ubuntu():
        move_env.pop("PAPERPULL_UBUNTU_CDP", None)
    try:
        proc = _panel_child(cmd, cwd=meta["dir"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace",
                                env=move_env)
    except Exception as e:
        return ["", "The new documents could not be moved to the documents folder (%s). "
                    "Settings, Documents folder, can move them." % type(e).__name__]
    try:
        proc.stdin.close()
    except OSError:
        pass
    said = [line.rstrip() for line in proc.stdout
            if run_result.parse(line.rstrip("\r\n"), mark) is None]
    code = proc.wait()
    _ubuntu_child_done(proc)
    if code:
        said.append("Not every new document was moved to the documents folder. Settings, "
                    "Documents folder, can move them.")
    return [""] + said


def _documents_account(app_name: str, account: str):
    apps = discover_apps()
    meta = apps.get(app_name)
    if meta is None or account not in meta["accounts"]:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    try:
        root = _account_root(meta, account)
    except ValueError:
        raise HTTPException(404, "PaperPull cannot find this account's folder. Check its config.json, "
                                 "or remove the provider and add it again.")
    return apps, meta, root


def _documents_answer(meta: dict, account: str, root: Path, apps: dict = None) -> dict:
    docs_root = _documents_root()
    if apps is None:
        apps = discover_apps()
    following, own = _documents_counts(apps, docs_root)
    # Why the folder the page would say they get from their next download
    # is one that run will refuse (_documents_before_run), or "".
    refused = ""
    if docs_root and DOCUMENTS_KEY not in _config_of(meta, account) and meta["name"] in apps:
        refused = (_in_root_problem(apps, meta["name"], account, docs_root)
                   or _root_held_problem(apps, docs_root) or "")
    left, unknown = _documents_left_and_unknown(meta, account)
    return {"documents_dir": _documents_of(meta, account), "output_dir": str(root),
            "documents_root": docs_root,
            "follows": bool(docs_root) and _follows_root(meta, account, docs_root),
            "in_root": _documents_for(meta, account, docs_root),
            "in_root_refused": refused,
            "following": following,
            "unfollowed": len(own),
            "own": own,
            "left": left,
            "left_unknown": unknown,
            "aliases_refused": _aliases_refused(meta, account),
            "kind_folders": _kind_folders_of(meta, account),
            "kept": list(KEPT_FOLDERS)}


def _aliases_refused(meta: dict, account: str) -> str:
    """What the Documents page says of the account's account_aliases when
    every run that saves or moves documents refuses it, "" otherwise. The
    count of documents left to move cannot see where they belong then."""
    naming = _naming()
    if naming is None:
        return ""
    cfg = _config_of(meta, account)
    return _aliases_of(naming, cfg)[1] or _kinds_of(naming, cfg)[1]


async def _folder_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    if not isinstance(body, dict):
        raise HTTPException(400, "expected a JSON object")
    folder = body.get("folder", "")
    if not isinstance(folder, str) or len(folder) > 1000:
        raise HTTPException(400, "folder is the folder's path as text")
    body["folder"] = folder.strip()
    return body


@app.get("/api/documents", dependencies=[Depends(_same_origin_only), Depends(_terms_first)])
def api_documents(app: str, account: str = "primary"):
    apps, meta, root = _documents_account(app, account)
    return _documents_answer(meta, account, root, apps=apps)


@app.post("/api/documents", dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
async def api_documents_save(request: Request):
    """Give one account a documents folder of its own, in its own config, a
    copy kept in Backups first, or, with "follow", set it back to its folder
    inside the one documents folder. An empty folder, or the account's own
    folder, is its own folder, kept as that even when a documents folder is
    set. Nothing is moved."""
    body = await _folder_body(request)
    # Off the event loop, since every account's config is read and a folder
    # on a share that does not answer would hold every other request.
    return await to_thread.run_sync(_save_account_documents, body)


def _save_account_documents(body: dict) -> dict:
    folder = body["folder"]
    app_name, account = str(body.get("app") or ""), str(body.get("account") or "primary")
    apps, meta, root = _documents_account(app_name, account)
    docs_root = _documents_root()
    follow = body.get("follow") is True
    if follow:
        folder = _documents_for(meta, account, docs_root)
    elif folder and Path(folder).is_absolute() and _within(folder, root) and _within(root, folder):
        # The account's own folder, where its documents go already.
        folder = ""
    if folder and follow:
        problem = _in_root_problem(apps, app_name, account, docs_root) or \
            _root_held_problem(apps, docs_root, skip=(app_name, account))
        if problem:
            raise HTTPException(400, "%s would get %s inside the Documents folder. %s"
                                % (_who(app_name, account), folder, problem))
    elif folder:
        problem = (_documents_problem(apps, app_name, account, folder)
                   or _own_in_root_problem(apps, app_name, account, folder, docs_root))
        if problem:
            raise HTTPException(400, problem)
    if folder:
        folder = os.path.normpath(folder)
    cfg_path = _account_config(meta, account)
    if not cfg_path.is_file():
        raise HTTPException(404, NO_CONFIG_YET % _who(app_name, account))
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    # Its own folder is written as "" while a documents folder is set, so
    # the account stays out of it, and is no setting at all when none is.
    written = _write_config(cfg_path, DOCUMENTS_KEY, folder, stamp, why="documents",
                            keep_empty=bool(docs_root) and body.get("follow") is not True)
    return dict(_documents_answer(meta, account, root, apps=apps), written=written)


@app.post("/api/documents/root",
          dependencies=[Depends(_same_origin_only), Depends(_terms_first), Depends(_not_in_sample)])
async def api_documents_root_save(request: Request):
    """Set or clear the one documents folder, in the panel's settings, and
    give every account that follows it its folder inside it, in its own
    config, a copy of each config kept in Backups first. An account with a
    folder of its own keeps it, unless "all" is True to apply it to all
    accounts. Every following account's folder has to pass, or nothing is
    saved. Nothing is moved. "all" is taken only with the folder already
    saved, the one whose accounts with a folder of their own the page
    listed before it was pressed."""
    body = await _folder_body(request)
    # Off the event loop, as an account's own folder is (_save_account_documents).
    return await to_thread.run_sync(_save_documents_root, body["folder"], body.get("all") is True)


def _save_documents_root(folder: str, apply_all: bool) -> dict:
    if _IMPORTING.locked():
        # An import fills in the configs it sets up, and the two would each
        # write a config the other had just read.
        raise HTTPException(409, "A history file is being imported. Save this once it has "
                                 "finished.")
    if apply_all and (not folder or os.path.normpath(folder) != _documents_root()):
        raise HTTPException(409, "Save the Documents folder first. Apply to every account "
                                 "then gives each account a folder inside it.")
    apps = discover_apps()
    root = folder or _documents_root({})
    if root:
        problem = _documents_root_problem(apps, root, force=apply_all)
        if problem:
            raise HTTPException(400, problem)
        if folder:
            root = os.path.normpath(folder)
    was = []

    def change(data):
        was.append(_documents_root(data))
        if folder:
            data[DOCUMENTS_ROOT_KEY] = root
        else:
            data.pop(DOCUMENTS_ROOT_KEY, None)

    try:
        _update_settings(change)
        old = was[0]
    except OSError as e:
        raise HTTPException(500, "Could not save the folder (%s). Try again." % e)
    missed = []
    written = _sync_documents(apps, old, force=apply_all, missed=missed)
    following, own = _documents_counts(apps, root)
    return {"documents_root": root, "written": old != root or bool(written),
            "configs": written, "following": following, "unfollowed": len(own),
            "own": own, "missed": missed}


# -- the sign-in browser (#302) ------------------------------------------------
#
# Each account's config has taken a "browser" setting since #222, read by
# its sign-in alike from the panel, the command line and PaperPull Server.
# Settings chooses one for every account and an account's More menu one for
# that account alone, and either is written into the config as that same
# setting, so nothing else reads a second place. The panel's settings keep
# only which value Settings chose (BROWSER_KEY) and which accounts have one
# of their own (BROWSER_OWN_KEY), and a run never reads either.
#
# Settings writes its choice into every account that follows it. An account
# follows it until one is chosen for it alone, and also stops following when
# its config names another value than the one Settings had, one written by
# hand say, which is then kept and listed as that account's own rather than
# overwritten. Same as Settings in the account's own choice follows it again.
# Not on PaperPull Server, where only its own Chrome is there to choose.

# Held from start to end of one change to the sign-in browsers, a save for
# every account or one for a single account, and by adding a person or a
# provider, so a person added meanwhile is either listed by the save or made
# after it with its value. The settings file itself is written through
# _update_settings, which keeps what any other endpoint wrote meanwhile.
_BROWSER_SETTINGS = threading.RLock()

BROWSER_KEY = "signin_browser"
BROWSER_OWN_KEY = "signin_browser_own"
# Accounts a save was changing and may not have finished, each with what it
# was after, so recovery never has to guess from a value that differs. A
# mapping from the account to {"by": "global" or "account", "to": the browser
# it was to hold, "own": whether it had a choice of its own before, "follow":
# whether a save for the account alone chose Same as Settings, "from": the
# browser in Settings before, and "unknown": true for an account whose config
# could not be read, so that nobody knew it followed}. By "global" the
# account was a follower and the next save for every account writes it as
# one. An unknown one is judged by its config once it can be read, a follower
# when it still holds "from" and a hand edit, so its own, when it holds
# anything else. By "account" it was the person's own explicit choice, which no save
# for every account overwrites. The key is the app, the account and the apps
# folder, each on its own line, so a folder moved to has none of the old
# one's marks. A key of the app and the account alone, as 0.76.0 wrote it,
# is read as one for the folder the panel is on, and is saved with that
# folder the next time marks are written. A list of pairs, as an earlier
# version wrote it, is read as by "global" in the same way.
BROWSER_UNSETTLED_KEY = "signin_browser_unsettled"
BROWSER_SAME = "same"
BROWSER_NAMES = {"auto": "Automatic", "installed": "A browser on this computer",
                 "bundled": "PaperPull's own Chromium", "edge": "Microsoft Edge",
                 "chrome": "Google Chrome", "brave": "Brave", "vivaldi": "Vivaldi",
                 "opera": "Opera"}


def _browser_core():
    from paperpull_core import browser
    return browser


def _browser_value(value):
    """A "browser" value as the core reads it (browser_setting), or None."""
    return _browser_core().browser_setting(value)


def _browser_global(data: Optional[dict] = None) -> str:
    data = _read_settings() if data is None else data
    return _browser_value(data.get(BROWSER_KEY)) or "auto"


def _browser_own_all(data: dict, here: str) -> set:
    """Every account with a choice of its own, as (app, account, apps
    folder). A pair, as 0.76.0 saved it, names no folder and is read as one
    for `here`."""
    got = data.get(BROWSER_OWN_KEY)
    out = set()
    if isinstance(got, list):
        for p in got:
            if isinstance(p, list) and len(p) == 3:
                out.add((str(p[0]), str(p[1]), str(p[2])))
            elif isinstance(p, list) and len(p) == 2:
                out.add((str(p[0]), str(p[1]), here))
    return out


def _browser_own(data: Optional[dict] = None, root: Optional[str] = None) -> set:
    """The accounts of the folder the panel is on, or `root`, that have a
    browser of their own, as {(app, account)}."""
    here = _marks_root() if root is None else root
    _migrate_legacy_marks(here)
    data = _read_settings() if data is None else data
    return {(a, b) for a, b, r in _browser_own_all(data, here) if r == here}


def _browser_own_saved(data: dict, own: set) -> None:
    data[BROWSER_OWN_KEY] = sorted([a, b, r] for a, b, r in own)
    if not data[BROWSER_OWN_KEY]:
        data.pop(BROWSER_OWN_KEY)


def _marks_root(root=None) -> str:
    """An apps folder, the one the panel is on when none is given, as marks
    name it. A save takes it once, at its start, and passes it on."""
    root = apps_root() if root is None else Path(root)
    try:
        root = root.resolve()
    except OSError:
        pass
    return os.path.normcase(str(root))


def _mark_key(name: str, account: str, root: str) -> str:
    # The folder last, since it is the only part that can hold a line break.
    return "%s\n%s\n%s" % (name, account, root)


def _browser_marks_all(data: dict, here: Optional[str] = None) -> dict:
    """Every mark saved, as {(app, account, apps folder): mark}. A mark
    0.76.0 saved, whose key names no folder, is read as one for the folder
    the panel is on, as it was the only one then."""
    got = data.get(BROWSER_UNSETTLED_KEY)
    here = _marks_root() if here is None else here
    out = {}
    if isinstance(got, dict):
        for key, mark in got.items():
            name, _, rest = str(key).partition("\n")
            account, sep, root = rest.partition("\n")
            mark = mark if isinstance(mark, dict) else {}
            to = mark.get("to")
            frm = mark.get("from")
            out[(name, account, root if sep else here)] = {
                "by": "account" if mark.get("by") == "account" else "global",
                "to": to if isinstance(to, str) else None,
                "own": mark.get("own") is True, "follow": mark.get("follow") is True,
                "from": frm if isinstance(frm, str) else None,
                "unknown": mark.get("unknown") is True}
    elif isinstance(got, list):
        for p in got:
            if isinstance(p, list) and len(p) == 2:
                out[(str(p[0]), str(p[1]), here)] = {
                    "by": "global", "to": None, "own": False, "follow": False,
                    "from": None, "unknown": False}
    return out


# Settings files whose marks of 0.76.0 have been given their folder.
_MARKS_MIGRATED: set = set()


def _migrate_legacy_marks(here: str, strict: bool = False) -> None:
    """The first time marks are read or written in this run, every mark
    saved without a folder (0.76.0's keys, or its list of pairs) is saved
    with `here`, the folder the panel is on at that moment, so a later move
    to another folder can never hand them to it. If it cannot be saved they
    are still read as `here`, and it is tried again. With `strict`, OSError
    instead, which a move to another folder takes as a refusal.""" 
    where = str(_settings_path())
    if where in _MARKS_MIGRATED:
        return

    def change(data):
        got = data.get(BROWSER_UNSETTLED_KEY)
        old = isinstance(got, list) or (isinstance(got, dict) and any(
            str(k).count("\n") < 2 for k in got))
        if old:
            data[BROWSER_UNSETTLED_KEY] = {
                _mark_key(a, b, r): m for (a, b, r), m
                in sorted(_browser_marks_all(data, here).items())}
        pairs = data.get(BROWSER_OWN_KEY)
        older = isinstance(pairs, list) and any(
            isinstance(p, list) and len(p) == 2 for p in pairs)
        if older:
            _browser_own_saved(data, _browser_own_all(data, here))
        return old or older
    try:
        _update_settings(change)
    except OSError:
        if strict:
            raise
        return
    _MARKS_MIGRATED.add(where)


def _set_apps_root(root: Path) -> None:
    """Remember another apps folder. Under the lock a browser save holds, so
    a save is never half in one folder and half in the next, and after
    0.76.0's marks, which name no folder, are tagged with the folder being
    left, so none is ever read as the new one's. When that cannot be saved
    the folder is not changed (OSError)."""
    with _BROWSER_SETTINGS:
        _migrate_legacy_marks(_marks_root(), strict=True)
        _update_settings(lambda d: d.__setitem__("apps_root", str(root.resolve())))


def _browser_marks(data: Optional[dict] = None, root: Optional[str] = None) -> dict:
    """The unsettled accounts of the folder the panel is on, as
    {(app, account): {"by", "to", "own", "follow"}}. Another folder's marks
    are kept and never read as these."""
    here = _marks_root() if root is None else root
    _migrate_legacy_marks(here)
    data = _read_settings() if data is None else data
    return {(name, account): mark for (name, account, r), mark
            in _browser_marks_all(data, here).items() if r == here}


def _browser_unsettled(data: Optional[dict] = None, root: Optional[str] = None) -> set:
    return set(_browser_marks(data, root))


def _mark(by: str, to, own: bool = False, follow: bool = False, frm=None,
          unknown: bool = False) -> dict:
    return {"by": by, "to": to, "own": own, "follow": follow, "from": frm, "unknown": unknown}


def _browser_update(own_add=(), own_drop=(), unsettled_add=None, unsettled_drop=(),
                    browser=None, root: Optional[str] = None) -> None:
    """The browser keys of the settings, changed through _update_settings:
    only these keys are written, from the file as it is now. Marks dropped
    first, then those in `unsettled_add`, a mapping of account to mark."""
    here = _marks_root() if root is None else root
    _migrate_legacy_marks(here)

    def change(data):
        own = (_browser_own_all(data, here) | {(*k, here) for k in own_add}) \
            - {(*k, here) for k in own_drop}
        marks = _browser_marks_all(data, here)
        for key in unsettled_drop:
            marks.pop((*key, here), None)
        marks.update({(*key, here): m for key, m in (unsettled_add or {}).items()})
        _browser_own_saved(data, own)
        if marks:
            data[BROWSER_UNSETTLED_KEY] = {_mark_key(a, b, r): m
                                           for (a, b, r), m in sorted(marks.items())}
        else:
            data.pop(BROWSER_UNSETTLED_KEY, None)
        if browser is not None:
            data[BROWSER_KEY] = browser
    _update_settings(change)


def _browser_choices(*also) -> list:
    """Automatic, then each brand installed here, then any value in `also`
    a config or Settings names already, so a choice made before is shown as
    it is rather than as another."""
    try:
        brands = _browser_core().installed_brands()
    except Exception:
        brands = []
    if _ubuntu():
        return [{"value": "auto", "name": "Google Chrome stable", "installed": "chrome" in brands}]
    values = ["auto"] + list(brands)
    for v in also:
        if v and v not in values:
            values.append(v)
    return [{"value": v, "name": BROWSER_NAMES.get(v, v), "installed": v in brands or v == "auto"
             or v in ("installed", "bundled")} for v in values]


def _browser_of(meta: dict, account: str):
    """The account's "browser" setting, read as a run reads it: "auto" when
    it names none, None when it names one PaperPull does not know."""
    return _browser_value(_config_of(meta, account).get("browser"))


def _browser_held(meta: dict, account: str) -> str:
    """What to say when a browser is already open on the account's sign-in
    port, or "". The next sign-in attaches to that window, whichever brand
    it is, or refuses it when it can tell the brand is another, so either
    way the window is closed first (core browser.open_signin_browser)."""
    port = _sign_in_port(meta, account)
    if not port:
        return ""
    try:
        if _ubuntu():
            if not _ubuntu_cdp(meta, account, port):
                return ubuntu.OTHER_WINDOW if _browser_core()._port_taken(str(port)) else ""
            held = True
        else:
            held = _browser_core().debug_port_holder(str(port))
    except Exception:
        return ""
    if not held:
        return ""
    return ("A browser window is still open on %s's sign-in port, %d. Close it before the "
            "next sign-in, since the sign-in uses the window already open there."
            % (_who_named(meta, account), port))


def _who_named(meta: dict, account: str) -> str:
    provider = _provider_of(meta)[0]
    return provider if account == "primary" else "%s (%s)" % (provider, account)


def _browser_body(body) -> str:
    """The value a request asks for, or a 400 naming the values there are."""
    value = body.get("browser") if isinstance(body, dict) else None
    # The page always names one, so an empty value, which a run reads as
    # auto, is refused here rather than written.
    known = _browser_value(value) if isinstance(value, str) and value.strip() else None
    if known is None:
        raise HTTPException(400, "browser must be one of %s" % ", ".join(BROWSER_NAMES))
    if _ubuntu() and known != "auto":
        raise HTTPException(400, "This edition uses Google Chrome stable for sign-in.")
    return known


def _browser_write(meta: dict, account: str, value: str, stamp: str) -> bool:
    cfg_path = _account_config(meta, account)
    if not cfg_path.is_file():
        return False
    return _write_config(cfg_path, "browser", value, stamp, why="browser")


def _browser_restore(meta: dict, account: str, was, stamp: str) -> bool:
    """An account's "browser" put back exactly as it was before a save that
    failed, a value of any kind or the key taken out again when it had none."""
    cfg_path = _account_config(meta, account)
    now = _config_of(meta, account).get("browser", _ABSENT)
    return _write_config(cfg_path, "browser", "", stamp, why="browser-restored", raw=was) \
        or (now is _ABSENT and was is _ABSENT) \
        or (now is not _ABSENT and was is not _ABSENT and json.dumps(now) == json.dumps(was))


@app.get("/api/browser", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                       Depends(_desktop_only)])
def api_browser(app: str = "", account: str = "primary"):
    """The sign-in browser Settings chose and what can be chosen, and with
    `app` that account's own, which follows Settings unless one was chosen
    for it. Under the lock a save and a change of folder hold, so what it
    lists is of one folder."""
    with _BROWSER_SETTINGS:
        return _api_browser_now(app, account)


def _api_browser_now(app: str, account: str):
    marks_root = _marks_root()
    data = _read_settings()
    chosen = _browser_global(data)
    out = {"browser": chosen, "own": [], "unsettled": [], "choices": _browser_choices(chosen)}
    unsettled = _browser_unsettled(data, marks_root)
    own = _browser_own(data, marks_root) - unsettled
    apps = discover_apps()
    # An account whose config names another value than Settings does is its
    # own choice, a hand-edited one included, whether or not a save has yet
    # found it so. Nothing is written here.
    for name, meta in apps.items():
        for account_name in meta.get("accounts") or []:
            if (name, account_name) not in unsettled \
                    and _account_config(meta, account_name).is_file() \
                    and _browser_of(meta, account_name) != chosen:
                own.add((name, account_name))
    for key, pairs in (("own", own), ("unsettled", unsettled)):
        for name, account_name in sorted(pairs):
            meta = apps.get(name)
            if meta and account_name in (meta.get("accounts") or []):
                out[key].append({"app": name, "account": account_name,
                                 "who": _who_named(meta, account_name),
                                 "browser": _browser_of(meta, account_name)})
    if app:
        if app not in apps:
            raise HTTPException(404, "That account is no longer here. Reload the page.")
        account = _account_named(apps[app], account)
        value = _browser_of(apps[app], account)
        out["account"] = {"app": app, "account": account, "browser": value,
                          "follows": (app, account) not in own and (app, account) not in unsettled,
                          "unsettled": (app, account) in unsettled,
                          "has_config": _account_config(apps[app], account).is_file()}
        out["choices"] = _browser_choices(chosen, value)
    return out


@app.post("/api/browser", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                        Depends(_desktop_only), Depends(_not_in_sample)])
async def api_browser_save(request: Request):
    """Choose the sign-in browser for every account that follows Settings,
    written into each one's config, a copy of each kept in Backups first."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    value = _browser_body(body)
    # Off the event loop, since every account's config is read and written
    # and each port is asked whether a browser is open on it.
    return await to_thread.run_sync(_save_browser, value)


def _provider_named(meta: dict) -> str:
    return _provider_of(meta)[0]


def _save_browser(value: str) -> dict:
    if _IMPORTING.locked():
        raise HTTPException(409, "A history file is being imported. Save this once it has "
                                 "finished.")
    with _BROWSER_SETTINGS:
        # Asked again here, since the sample can have been turned on while
        # this waited for the lock, and a save then would change the sample.
        _not_in_sample()
        # The folder this save is for, taken once. Every mark it reads or
        # writes is that folder's, whatever the panel is moved to meanwhile.
        marks_root = _marks_root()
        data = _read_settings()
        old = _browser_global(data)
        own = _browser_own(data, marks_root)
        marks = _browser_marks(data, marks_root)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        accounts, unreadable, unread = [], [], []
        n = 0
        for name, meta in discover_apps().items():
            for account in meta["accounts"]:
                if not _account_config(meta, account).is_file():
                    continue
                n += 1
                if not isinstance(_read_json(_account_config(meta, account)), dict):
                    # Left out, and no choice of its own either.
                    unreadable.append("account %d's settings file could not be read" % n)
                    unread.append((name, account))
                    continue
                accounts.append((n, name, meta, account))
        # A config naming another value than Settings does, in an account no
        # save was changing, was set by hand. It is recorded as that
        # account's own, and saved before anything else changes, so no later
        # save, this one failing or not, takes it for one that follows
        # Settings and overwrites it. An account with a mark is never
        # guessed at from its value, since the mark says what was meant.
        found = [(name, account) for n, name, meta, account in accounts
                 if (name, account) not in own and (name, account) not in marks
                 and _browser_of(meta, account) != old]
        # An account that could not be read when it was marked is judged now
        # it can be. Holding what Settings held then, it followed. Holding
        # anything else, it was set by hand, and is its own.
        hand = {(name, account) for n, name, meta, account in accounts
                if marks.get((name, account), {}).get("unknown")
                and _browser_of(meta, account) != marks[(name, account)]["from"]}
        found += sorted(hand)
        kept = [_who_named(meta, account) for n, name, meta, account in accounts
                if (name, account) in found]
        own |= set(found)
        if found:
            try:
                _browser_update(own_add=found, root=marks_root)
            except OSError:
                raise HTTPException(500, "The choice could not be saved, so nothing was changed. "
                                         "Try again.")
        # What each account is to hold. One a save for it alone was
        # changing is finished as that choice, its own with that value, or
        # following Settings. A follower is written the new choice. One with
        # a choice of its own and no mark is left alone.
        targets, verified, finish, notes = [], [], {}, {}
        for n, name, meta, account in accounts:
            key = (name, account)
            mark = marks.get(key)
            if key in hand:
                continue
            if mark and mark["by"] == "account":
                goal = value if mark["follow"] else (mark["to"] or _browser_of(meta, account))
                finish[key] = mark
            elif key in own:
                continue
            else:
                goal = value
                if mark is None and _browser_of(meta, account) != value:
                    notes[key] = _mark("global", value, frm=old)
                elif mark is not None:
                    notes[key] = _mark("global", value, frm=mark["from"] or old)
            if _browser_of(meta, account) != goal:
                targets.append((n, name, meta, account, goal))
            elif mark is not None:
                verified.append((n, name, meta, account))
        # An unreadable follower is recorded as one, by this save, so once
        # it can be read it is written like the rest, never taken for a
        # choice of its own.
        for key in unread:
            mark = marks.get(key)
            if mark is None and key not in own:
                notes[key] = _mark("global", value, frm=old, unknown=True)
            elif mark is not None and mark["by"] == "global" and key not in own:
                notes[key] = _mark("global", value, frm=mark["from"] or old,
                                   unknown=mark["unknown"])
        # What is about to change is written down first, so a crash, a
        # restart or a put back that fails leaves each of these accounts
        # marked and never taken for a choice of its own. If it cannot be
        # written, no config is touched.
        if notes:
            try:
                _browser_update(unsettled_add=notes, root=marks_root)
            except OSError:
                raise HTTPException(500, "The choice could not be saved, so no account was "
                                         "changed.%s Try again." % (
                                             " An account with a browser set by hand was recorded "
                                             "as its own." if kept else ""))
        # All the configs or none. Each one written keeps what it held, and
        # when one cannot be written they all go back, so a retry finds
        # exactly what this save found.
        done, failed = [], None
        for n, name, meta, account, goal in targets:
            was = _config_of(meta, account).get("browser", _ABSENT)
            if _browser_write(meta, account, goal, stamp):
                done.append((n, name, meta, account, was))
            else:
                failed = (n, meta)
                break

        def put_back() -> list:
            """Every config written goes back. The marks the save made for
            accounts that went back are taken away again, or put back as they
            were, if that can be saved, and the numbers of the accounts that
            would not go back are returned, still marked."""
            lost = [n for n, name, meta, account, was in done
                    if _browser_restore(meta, account, was, stamp) is False]
            lost_keys = {(name, account) for n, name, meta, account, was in done
                         if n in lost}
            clear = [key for key in notes if key not in marks and key not in lost_keys
                     and key not in unread]
            again = {key: marks[key] for key in notes if key in marks and key not in lost_keys
                     and key not in unread}
            try:
                _browser_update(unsettled_drop=clear, unsettled_add=again, root=marks_root)
            except OSError:
                # They stay marked, which only has the next save write them.
                pass
            return [str(n) for n in lost]

        def lost_said(lost: list) -> str:
            return ("" if not lost else
                    " Account %s could not be put back as it was, so its browser setting is "
                    "unsettled, and saving the choice again writes it." % ", ".join(lost))

        def left(lost: list) -> str:
            return "no account was left changed" if not lost else "Settings was not changed"

        def skipped() -> str:
            return "" if not unreadable else " " + "; ".join(unreadable) + "."

        if failed:
            lost = put_back()
            raise HTTPException(500, "The browser could not be changed for account %d (%s), since "
                                     "its settings could not be written. The choice in Settings "
                                     "stayed as it was and %s.%s%s%s Try again."
                                % (failed[0], _provider_named(failed[1]), left(lost),
                                   " An account with a browser set by hand was recorded as "
                                   "its own." if kept else "", lost_said(lost), skipped()))
        # Settled by this save, so their marks go. One a save for it alone
        # was changing becomes its own choice, or follows Settings again.
        settled = [(name, account) for n, name, meta, account, goal in targets] \
            + [(name, account) for n, name, meta, account in verified]
        settled += [key for key in finish if key not in settled]
        settled += [key for key in hand if key not in settled]
        try:
            _browser_update(
                browser=value, unsettled_drop=settled,
                own_add=[key for key, m in finish.items() if not m["follow"]],
                own_drop=[key for key, m in finish.items() if m["follow"]],
                root=marks_root)
        except OSError:
            lost = put_back()
            raise HTTPException(500, "The choice could not be saved, and %s.%s%s Try again."
                                % (left(lost), lost_said(lost), skipped()))
        # Every account that now holds a browser it did not before is asked
        # whether a window is open on its port, those written here and those
        # an earlier save wrote and left marked.
        changed = [(meta, account) for n, name, meta, account in verified]
        changed += [(meta, account) for n, name, meta, account, was in done]
        written = len(done)
        # What was written, account by account, for the panel to word each,
        # never assuming the browser chosen here, since an account finished
        # from an earlier save of its own holds the one it was given.
        results = [{"account": n, "provider": _provider_named(meta),
                    "browser": _browser_of(meta, account)}
                   for n, name, meta, account, was in done]
    # Asked of each port outside the lock, since each can take a while.
    close_first, seen = [], set()
    for meta, account in changed:
        if (meta["name"], account) in seen:
            continue
        seen.add((meta["name"], account))
        said = _browser_held(meta, account)
        if said:
            close_first.append(said)
    return {"browser": value, "written": written, "kept": kept, "close_first": close_first,
            "unreadable": unreadable, "results": results}


@app.post("/api/browser/account", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                                Depends(_desktop_only), Depends(_not_in_sample)])
async def api_browser_account(request: Request):
    """Choose the sign-in browser for one account alone, or with "same" have
    it follow Settings again, written into that account's config."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    body = body if isinstance(body, dict) else {}
    return await to_thread.run_sync(_save_account_browser, body)


def _save_account_browser(body: dict) -> dict:
    # The lock first, before the folder is taken or an app looked for, so the
    # folder cannot change under the save.
    with _BROWSER_SETTINGS:
        _not_in_sample()
        return _save_account_browser_now(body)


def _save_account_browser_now(body: dict) -> dict:
    name = str(body.get("app") or "")
    apps = discover_apps()
    if name not in apps:
        raise HTTPException(404, "That account is no longer here. Reload the page.")
    meta = apps[name]
    account = _account_named(meta, body.get("account"))
    if (name, account) in _RUNS:
        raise HTTPException(409, "Wait for the run on %s to finish first." % _who(name, account))
    cfg_path = _account_config(meta, account)
    if not cfg_path.is_file():
        raise HTTPException(404, NO_CONFIG_YET % _who(name, account))
    if not server_mode.own_file(cfg_path):
        raise HTTPException(409, "%s's settings file is a link, so its browser was not changed."
                            % _who(name, account))
    with _BROWSER_SETTINGS:
        marks_root = _marks_root()
        data = _read_settings()
        follows = body.get("browser") == BROWSER_SAME
        value = _browser_global(data) if follows else _browser_body(body)
        before = _browser_of(meta, account)
        was = _config_of(meta, account).get("browser", _ABSENT)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        here = (name, account)
        own_before = here in _browser_own(data, marks_root)
        prior = _browser_marks(data, marks_root).get(here)
        # What was chosen is written down first, as the person's own explicit
        # choice, so a crash or a put back that fails is finished as that
        # choice and never undone by a save for every account. If it cannot
        # be written, the config is not touched.
        if before != value:
            try:
                _browser_update(unsettled_add={here: _mark("account", value, own_before, follows)},
                                root=marks_root)
            except OSError:
                raise HTTPException(500, "The choice could not be saved, so the browser was not "
                                         "changed. Try again.")

        def forget():
            """The mark as it was before this save, once the config is as it was."""
            try:
                _browser_update(unsettled_drop=[here], unsettled_add={here: prior} if prior else None,
                                root=marks_root)
            except OSError:
                pass

        written = before != value and _write_config(
            cfg_path, "browser", value, stamp, why="browser",
            when=lambda _cfg: (name, account) not in _RUNS)
        if before != value and not written:
            forget()
            raise HTTPException(409, "%s's settings could not be written, so its browser was not "
                                     "changed." % _who(name, account))
        try:
            _browser_update(own_add=[] if follows else [here],
                            own_drop=[here] if follows else [],
                            unsettled_drop=[here], root=marks_root)
        except OSError:
            put_back = written and _browser_restore(meta, account, was, stamp) is False
            if written and not put_back:
                forget()
            raise HTTPException(500, "The choice could not be saved, and %s. Try again." % (
                "the browser could not be put back as it was, so it is unsettled for this account"
                if put_back else "the browser was left as it was"))
    # Asked when a mark was cleared as well, since an earlier try may have
    # written the browser and left a window open on the old one.
    said = _browser_held(meta, account) if (written or prior) else ""
    return {"app": name, "account": account, "browser": value, "follows": follows,
            "written": bool(written), "close_first": [said] if said else []}


@app.on_event("startup")
def _tag_old_marks_at_start() -> None:
    """0.76.0's marks name no folder. They are tagged with the folder the
    panel starts on before anything reads them."""
    try:
        with _BROWSER_SETTINGS:
            _migrate_legacy_marks(_marks_root())
    except Exception:
        pass


# -- the terms of use ---------------------------------------------------------
#
# TERMS.md, accepted from the page the first time it opens, once for each
# version of the terms. The version is the terms' effective date, the date at
# the top of TERMS.md, so changing the terms means changing both, and the
# page asks again. The answer is kept in the settings file, so on the server
# it lives in /config and is asked once for the box, not once per browser.
# The page is told in the HTML whether to ask, so nothing waits on a request,
# and a page that cannot save the answer still goes on, asking again next
# time. The apps' own commands do not ask.
TERMS_VERSION = "2026-10-13"


def terms_due() -> bool:
    return _read_settings().get("terms_accepted") != TERMS_VERSION


@app.post("/api/terms", dependencies=[Depends(_same_origin_only)])
async def api_terms(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    if not isinstance(body, dict) or body.get("accepted") != TERMS_VERSION:
        raise HTTPException(409, "The terms have changed. Reload the page to read them.")
    global _TERMS_TAKEN
    _TERMS_TAKEN = True
    try:
        _update_settings(lambda d: d.__setitem__("terms_accepted", TERMS_VERSION))
    except OSError as e:
        raise HTTPException(500, "Could not save the answer (%s)." % e)
    return {"accepted": TERMS_VERSION}


# -- updates -----------------------------------------------------------------
#
# The panel can ask GitHub whether a newer PaperPull exists, and on a Mac
# installed from the disk image or on Windows installed by setup.exe, install
# it (gui/updater.py). PRIVACY.md says the program contacts nothing unless the
# person asked, so nothing here runs at launch or in the background. The check
# is off until the person turns it on in Settings, and turning it on asks
# nobody. It only shows the button that does. The one request is the one that
# button starts, and the button says it contacts github.com. PaperPull Server
# asks the same way and installs nothing, since a container cannot replace its
# own image, so the page gives the steps that take the new one (_desktop_only
# on install and restart). The Store edition updates through the Store, so it
# is offered none of this (updater.offered).

_update_ability = {}


def _updates_offered() -> None:
    """Refuse the update routes in the Store edition, which the Store updates."""
    if not updater.offered():
        raise HTTPException(404, "this edition updates through the Microsoft Store")


def _update_edition() -> str:
    """server, mac, windows, portable or other, for what the page offers."""
    return "server" if server_mode.enabled() else updater.edition()


def _release_kind() -> str:
    """Which release file would install this copy. None does on the server."""
    return "" if server_mode.enabled() else updater.install_kind()


def _can_install_here() -> tuple:
    """Whether this copy could replace itself. Asking codesign is slow enough
    to do once."""
    if server_mode.enabled():
        return False, ""
    where, kind = updater.install_location(), updater.install_kind()
    key = (kind, str(where))
    if key not in _update_ability:
        _update_ability[key] = updater.can_install(where, kind)
    return _update_ability[key]


def _update_state() -> dict:
    s = _read_settings()
    enabled = s.get("update_check") is True
    latest = s.get("update_latest") if enabled else None
    latest = latest if isinstance(latest, dict) else {}
    ver = latest.get("version")
    newer = bool(updater.parse_version(ver)) and updater.is_newer(ver, VERSION)
    edition = _update_edition()
    missing = edition == "ubuntu" and newer and not latest.get("installable")
    ok, why = _can_install_here()
    checked = s.get("update_checked_at") if enabled else 0
    return {
        "current": VERSION,
        "edition": edition,
        "enabled": enabled,
        "checked_at": checked if isinstance(checked, (int, float)) else 0,
        "newer": newer and not missing,
        **({"ubuntu_missing": True} if missing else {}),
        "latest": ver if newer else "",
        "page": updater.RELEASE_PAGE + "v" + ver if newer else "",
        "can_install": bool(newer and ok and latest.get("installable")),
        "why": "" if ok else why,
        "install": updater.INSTALL.snapshot(),
    }


def _update_check() -> dict:
    """Ask GitHub once, because the person pressed the button."""
    if _read_settings().get("update_check") is not True:
        raise HTTPException(409, "The update check is off. Turn it on in Settings first.")
    try:
        rel = updater.check_latest(VERSION, kind=_release_kind())
    except updater.UpdateError as e:
        raise HTTPException(502, str(e))
    # Read again, since the answer can take seconds and the settings may have
    # been saved meanwhile. A check turned off while it waited keeps nothing.
    def keep(s):
        if s.get("update_check") is not True:
            return False
        s["update_checked_at"] = time.time()
        s["update_latest"] = {"version": rel["version"], "installable": bool(rel["asset"])}

    try:
        kept = _update_settings(keep)
    except OSError as e:
        raise HTTPException(500, "could not save the answer: %s" % e)
    if not kept:
        raise HTTPException(409, "The update check was turned off, so its answer was not kept.")
    return _update_state()


@app.get("/api/update", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                      Depends(_updates_offered)])
def api_update():
    """What is known, with no request to anyone."""
    return _update_state()


@app.post("/api/update/setting", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                               Depends(_updates_offered), Depends(_not_in_sample)])
async def api_update_setting(request: Request):
    """Turn the check on or off. Neither asks anybody anything."""
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "expected a JSON body")
    if not isinstance(body, dict) or not isinstance(body.get("check"), bool):
        raise HTTPException(400, "check must be true or false")
    def change(data):
        data["update_check"] = body["check"]
        if not body["check"]:
            data.pop("update_latest", None)
            data.pop("update_checked_at", None)

    try:
        _update_settings(change)
    except OSError as e:
        raise HTTPException(500, "could not save the answer: %s" % e)
    return _update_state()


@app.post("/api/update/check", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                             Depends(_updates_offered), Depends(_not_in_sample)])
async def api_update_check():
    """The person pressed Check github.com for an update. The only route
    that asks GitHub whether a newer version exists."""
    return await to_thread.run_sync(_update_check)


@app.post("/api/update/install", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                               Depends(_desktop_only), Depends(_updates_offered),
                                               Depends(_not_in_sample)])
def api_update_install():
    """Download the new version and prove it is genuine. Nothing is replaced
    until the person presses restart."""
    if _ubuntu():
        raise HTTPException(409, updater.can_install(None, "ubuntu")[1])
    state = _update_state()
    if not state["newer"]:
        raise HTTPException(409, "PaperPull is up to date")
    if not state["can_install"]:
        raise HTTPException(409, state["why"] or "this copy cannot update itself")
    updater.INSTALL.start(VERSION, updater.install_location(), kind=updater.install_kind())
    return _update_state()


def _exit_soon() -> None:
    """Stop this panel a moment from now, after the answer has gone out. A
    page streaming a run can hold a graceful stop open, so there is a second,
    harder stop behind it. On Windows os.kill ends a process at once with the
    signal's number as its exit code, and a terminal can keep the window of a
    program that did not end with 0 open, so there it ends with 0."""
    import signal

    def go():
        time.sleep(1.0)
        if sys.platform == "win32":
            os._exit(0)
        os.kill(os.getpid(), signal.SIGINT)
        time.sleep(4.0)
        os._exit(0)
    threading.Thread(target=go, daemon=True).start()


_ubuntu_quit = None
_UBUNTU_CHILDREN = set()
_UBUNTU_CHILD_LOCK = threading.Lock()
_UBUNTU_STOPPING = False


def _panel_child(*args, **kwargs):
    if not _ubuntu():
        return subprocess.Popen(*args, **kwargs)
    with _UBUNTU_CHILD_LOCK:
        if _UBUNTU_STOPPING:
            raise OSError("PaperPull is closing")
        proc = subprocess.Popen(*args, **kwargs, start_new_session=True)
        _UBUNTU_CHILDREN.add(proc)
        return proc


def _ubuntu_child_done(proc) -> None:
    if _ubuntu():
        with _UBUNTU_CHILD_LOCK:
            if proc in _UBUNTU_CHILDREN and not _UBUNTU_STOPPING:
                _signal_run(proc, signal.SIGTERM)
                _UBUNTU_CHILDREN.discard(proc)


def _signal_run(proc, sig) -> None:
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        pass


def _ubuntu_stop_children() -> None:
    global _UBUNTU_STOPPING
    with _UBUNTU_CHILD_LOCK:
        _UBUNTU_STOPPING = True
        children = list(_UBUNTU_CHILDREN)
    for proc in children:
        _signal_run(proc, signal.SIGTERM)
    deadline = time.monotonic() + 5
    for proc in children:
        try:
            proc.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
        _signal_run(proc, signal.SIGKILL)
        proc.wait()


@app.post("/api/ubuntu/quit", dependencies=[Depends(_same_origin_only), Depends(_desktop_only)])
async def api_ubuntu_quit():
    global _UPDATE_RESTARTING
    # Only the Ubuntu host sets this.
    if _ubuntu_quit is None:
        raise HTTPException(404)
    if _what_an_exit_would_cut():
        raise HTTPException(409, "Finish or stop the current work, then quit PaperPull.")
    _UPDATE_RESTARTING = True
    asyncio.get_running_loop().call_later(0.25, _ubuntu_quit)
    return {"closing": True}


@app.get(_UBUNTU_INSTALL_EVENTS, dependencies=[Depends(_same_origin_only), Depends(_desktop_only)])
async def api_ubuntu_install():
    if _ubuntu_quit is None:
        raise HTTPException(404)

    async def stream():
        while True:
            message = _ubuntu_install_message()
            if message:
                yield _event(message)
                return
            if _UPDATE_RESTARTING:
                return
            await async_sleep(0.25)

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/api/ubuntu/chrome", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                              Depends(_desktop_only)])
def api_ubuntu_chrome():
    if not _ubuntu():
        raise HTTPException(404)
    return {"installed": bool(ubuntu.chrome()), "help": ubuntu.MISSING_CHROME,
            "page": ubuntu.CHROME_URL}


def _what_an_exit_would_cut() -> str:
    """Why the panel must not exit now, or "". Every run the panel started
    stays in _RUNS until it has been noted, a Rename, a Move and Review Names
    included, a history import holds _IMPORTING (api_finishing), and a
    transactions spreadsheet being built is in _BUILDING. On a Mac nothing
    else would see that last one, since the swap waits only for the panel
    and the host around it (updater.start_swap)."""
    if _RUNS or _RUNNING:
        return ("A download, a Rename or a Move is going on. Wait for it to finish, "
                "or stop the download, then restart to update.")
    if _IMPORTING.locked():
        return "A history file is being imported. Restart to update once it has finished."
    if _BUILDING:
        return ("A transactions spreadsheet is being built. Restart to update once it "
                "has finished.")
    return ""


# Set once the update is about to stop the panel, so no run, Review Names or
# history import starts in the second before it does.
_UPDATE_RESTARTING = False
_RESTARTING_SAYS = "PaperPull is restarting to update. Start this again once it has opened."


@app.post("/api/update/restart", dependencies=[Depends(_same_origin_only), Depends(_terms_first),
                                               Depends(_desktop_only), Depends(_updates_offered),
                                               Depends(_not_in_sample)])
def api_update_restart():
    global _UPDATE_RESTARTING
    if _ubuntu():
        raise HTTPException(409, updater.can_install(None, "ubuntu")[1])
    why = _what_an_exit_would_cut()
    if why:
        raise HTTPException(409, why)
    held = []   # this press set _UPDATE_RESTARTING, and only it may clear it

    def hold() -> str:
        # On the event loop, where every run, Review Names list and import
        # checks _UPDATE_RESTARTING and claims itself with nothing awaited
        # between, so none can slip in between this look and the hold.
        global _UPDATE_RESTARTING
        if _UPDATE_RESTARTING:
            return "PaperPull is already restarting to update."
        why = _what_an_exit_would_cut()
        if not why:
            _UPDATE_RESTARTING = True
            held.append(True)
        return why

    def last_look() -> str:
        # The staged app was checked again first, which takes a while, so
        # look again now.
        try:
            return from_thread.run_sync(hold)
        except RuntimeError:   # called straight, not from the server's worker thread
            return hold()
    try:
        updater.INSTALL.restart(last_look)
    except updater.UpdateError as e:
        if held:
            _UPDATE_RESTARTING = False
        raise HTTPException(409, str(e))
    except Exception as e:
        if held:
            _UPDATE_RESTARTING = False
        raise HTTPException(500, "could not start the update: %s" % e)
    _exit_soon()
    return {"restarting": True}


# The line along the bottom of the page. The desktop one says the panel runs
# on this computer and offers the paid Store edition. Neither is true of
# PaperPull Server, which is free and runs on a box of the person's own, so
# the server says that instead and keeps only the donation link.
FOOTER_DESKTOP = (
    '<span>PaperPull v__VERSION__ &middot; read-only, runs locally</span>\n'
    '  <span>Free, and it costs money to make. Show your appreciation: '
    '<a href="https://ko-fi.com/rheeloaded" target="_blank" rel="noopener">donate on Ko-fi</a> or '
    '<a href="https://github.com/rheeloaded/paperpull#support" target="_blank" rel="noopener">'
    'buy the Store edition</a></span>')
FOOTER_SERVER = (
    '<span>PaperPull Server v__VERSION__ &middot; read-only, runs on your own server</span>\n'
    '  <span>Free, and it costs money to make. If it saves you time, you can '
    '<a href="https://ko-fi.com/rheeloaded" target="_blank" rel="noopener">donate on Ko-fi</a>.</span>')


# The panel's page carries its whole script inline, in one block.
_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.S)


def _script_policy(page: str) -> str:
    """The page's policy for scripts. Only the very script the page was
    served with may run, named by its hash, so a script that found its way
    into the page some other way, through a name or a title shown in it,
    never runs, and nor does a plugin or a frame of another kind. The
    browser hashes a script with its line breaks made plain, and _page
    reads the files that way, so the hash is of the very text it hashes."""
    hashes = []
    for script in _SCRIPT_RE.findall(page):
        digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
        hashes.append("'sha256-%s'" % digest)
    return ("script-src %s; object-src 'none'; base-uri 'none'; form-action 'self'"
            % (" ".join(hashes) or "'none'"))


def index() -> str:
    """The panel's page, filled in for this edition and this person."""
    server = server_mode.enabled()
    bar = server_mode.server_bar() if server else ""
    footer = FOOTER_SERVER if server else FOOTER_DESKTOP
    dev = _dev_info()
    on_ubuntu = _ubuntu()
    documents_clear = ("Restore the default Documents folder" if on_ubuntu
                       else "Keep documents in the provider's folder")
    page = (HTML.replace("__FOOTER__", footer)
            .replace("__VERSION__", VERSION).replace("__SERVER_BAR__", bar)
            .replace("__SERVER__", "true" if server else "false")
            .replace("__UBUNTU__", "true" if on_ubuntu else "false")
            .replace("__DOCUMENTS_CLEAR__", documents_clear)
            .replace("__TERMS_VERSION__", TERMS_VERSION)
            .replace("__TERMS_DUE__", "true" if terms_due() else "false"))
    if dev:
        status_suffix = "" if dev.get("clean") else "*"
        badge_text = f"dev: {dev['branch']}{status_suffix}"
        # The details are a card the stylesheet shows the moment the badge is
        # hovered, or the brand link has the keyboard. A native title tooltip
        # waits for the pointer to rest and goes on any movement (Chrome on
        # macOS), so it took several tries to read.
        rows = "".join("<dt>%s</dt><dd>%s</dd>" % (label, html.escape(value, quote=False))
                       for label, value in (("Branch", dev["branch"]), ("Commit", dev["commit"]),
                                            ("Status", "clean" if dev.get("clean") else "modified")))
        dev_badge_html = (f'<span id="devbadge" class="badge dev-badge">'
                          f'{html.escape(badge_text, quote=False)}'
                          f'<span class="dev-card" role="tooltip"><dl>{rows}</dl></span></span>')
        page = page.replace('<span id="devbadge" class="badge dev-badge" hidden></span>', dev_badge_html, 1)

        about_text = (
            f'<p class="muted small" id="g-dev-info" style="margin-top: 8px;">'
            f'<b>Development branch:</b> {html.escape(dev["branch"], quote=False)} '
            f'({html.escape("clean" if dev.get("clean") else "modified", quote=False)})<br>'
            f'<b>Commit:</b> <code>{html.escape(dev["commit"], quote=False)}</code></p>'
        )
        page = page.replace('<p class="muted small" id="g-dev-info" hidden style="margin-top: 8px;"></p>', about_text, 1)

    return page


@app.get("/", response_class=HTMLResponse)
def panel_page():
    """The panel's page, with the policy that lets only its own script run."""
    page = index()
    return HTMLResponse(page, headers={"Content-Security-Policy": _script_policy(page)})


# The PaperPull icon, for the browser tab the panel opens in. There is one
# icon file, and each kind of copy keeps it in its own place, the repo and
# the server image in packaging/ beside this folder, the Windows package and
# the Mac bundle's Resources right beside it.
_ICON_PLACES = (HERE.parent / "packaging" / "paperpull.ico",
                HERE.parent / "paperpull.ico")


def _icon_file() -> Optional[Path]:
    return next((p for p in _ICON_PLACES if p.is_file()), None)


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    """The icon itself. It is the same for everyone and says nothing about
    the person, so it is served to any request, the way a page's icon is."""
    icon = _icon_file()
    if icon is None:
        raise HTTPException(404, "no icon")
    return Response(content=icon.read_bytes(), media_type="image/x-icon",
                    headers={"Cache-Control": "max-age=86400"})


STATIC = HERE / "static"
PANEL_CSS = (STATIC / "app.css").read_text(encoding="utf-8")


def _page() -> str:
    """The panel's one page, from gui/static. index.html is the page with
    __CSS__ and __JS__ where its style and script go, so the page still
    arrives whole in one answer and nothing else needs a route. Read once,
    at import. A copy missing any of the three is a broken build, and says
    so here rather than serving half a page."""
    def read(name):
        return (STATIC / name).read_text(encoding="utf-8")
    return (read("index.html").replace("__CSS__", PANEL_CSS, 1)
            .replace("__JS__", read("app.js"), 1))


HTML = _page()
