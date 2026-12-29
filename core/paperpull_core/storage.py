"""Filesystem, filename, CSV and progress storage shared by every PaperPull app.

Provider-specific facts (name, folders, routing, columns, config defaults)
come from the AppSpec the app binds at import time - see spec.py.

All writes are local. JSON files are written atomically (temp file + replace)
and CSV/JSON files are backed up with a timestamp before being rewritten.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import sys
import shutil
import tempfile
import time
import unicodedata
from datetime import datetime
from pathlib import Path, PurePath
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from weakref import WeakValueDictionary

from . import shared_folder
from .characters import json_escaped, whole_characters, whole_json
from .redact import set_owner_words, set_private_words
from .run_reporting import on_one_line, one_line
from .sheets import read_stored, read_stored_row, store_value
from .spec import INFRASTRUCTURE_FOLDERS, RECEIPT

# ---------------------------------------------------------------------------
# Paths / configuration
# ---------------------------------------------------------------------------

_SPEC = None
_PATHS = WeakValueDictionary()
DOCUMENT_KEY_COLUMN = "Document Key"

# Logs, Diagnostics and Backups, which every app has and which hold a run's
# own records and never a document. Manual Review, the fourth folder every
# app has, is where a document is put aside.
_RECORD_FOLDERS = {folder.attr for folder in INFRASTRUCTURE_FOLDERS} - {"manual_review"}
# The folders that stay in the output folder, beside the run's records,
# whatever documents_dir says (#102). Manual Review is one of them, since a
# file put aside there failed its check and must never reach a folder
# another program watches.
_KEPT_WITH_RECORDS = {folder.attr for folder in INFRASTRUCTURE_FOLDERS}

# The documents folder load_config read for each output folder, by
# _folder_key of that folder (#102). Paths reads it, so every app gets it
# from the Paths it builds from its config's output_dir.
_DOCUMENTS = {}
# The account documents folders load_config read for each output folder, by
# _folder_key of that folder (#201). A dict of {account_name: documents_dir}.
_ACCOUNT_DOCUMENTS = {}
# The output folders whose account files documents straight into its
# documents folder, with no folder of their kind (#201), by _folder_key, as
# load_config read "kind_folders": false in each one's config.
_FLAT = set()
# Each documents folder an account's documents were moved to, a JSON list
# of full paths in its output folder (Paths.documents_roots).
DOCUMENTS_FOLDERS = "documents-folders.json"
# Each of those the Move filed documents in without a folder of their kind
# (#201), so documents are looked for in it as a whole, and in no other.
FLAT_DOCUMENTS_FOLDERS = "documents-folders-flat.json"
# Each document the Move filed in such a folder, by its size and SHA-256,
# never its name or path, so a file renamed there later is still known. A
# file of such a folder is the account's only when it is one of these, so a
# record naming some other file in a broad folder, Documents say, never has
# Rename, the Move or a repair touch it (Paths.filed_here).
# Under "roots", for the same size and SHA-256, the documents folder each
# copy with those bytes was filed in, by the SHA-256 of its path
# (folder_digest) and never the path, so Rename and the Move take one folder
# for where a document is filed once two documents folders nest (#429,
# Paths.filed_roots). A list an earlier version wrote has none, and an
# earlier version reads past them.
FILED_FLAT = "documents-filed-flat.json"


class FlatRoot(type(Path())):
    """A documents folder filed without kind folders (#201), as
    Paths.filing_folders lists it. A file in it, outside every other folder
    listed, is held only when `holds` says PaperPull filed it there
    (renaming.held_document). A path made from it, its children or where it
    really is, is a plain Path, so nothing made from it is taken for it."""

    holds = None

    def with_segments(self, *segments):
        return Path(*segments)


def flat_root(path, holds) -> FlatRoot:
    """`path` as a FlatRoot whose files are held as `holds` says."""
    root = FlatRoot(path)
    root.holds = holds
    return root
# The config file load_config last read, which Login asks about, since a
# sign-in is opened on that config's port (ports.say_at_sign_in).
_CONFIG_READ = None
# The path load_config was last given for that file, as it was given
# (_file_given).
_CONFIG_GIVEN = None


def _folder_key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def folder_digest(path) -> str:
    """A documents folder as FILED_FLAT names it, which holds no path."""
    return hashlib.sha256(_folder_key(path).encode("utf-8", "surrogatepass")).hexdigest()


def _paths_for(directory):
    folder = Path(os.path.abspath(directory))
    for parent in (folder, *folder.parents):
        paths = _PATHS.get(_folder_key(parent))
        if paths is not None:
            return paths
    return None


def documents_dir_for(output_dir) -> str:
    """The documents folder load_config read for this output folder, or ""
    when documents go to the output folder itself."""
    return _DOCUMENTS.get(_folder_key(output_dir), "")


def account_documents_dirs_for(output_dir) -> Dict[str, str]:
    """The account documents folders load_config read for this output folder,
    or {} when none are set (#201)."""
    return dict(_ACCOUNT_DOCUMENTS.get(_folder_key(output_dir), {}))


def kind_folders_for(output_dir) -> bool:
    """Whether documents of this output folder's account are filed in a
    folder of their kind inside its documents folder, as they always were,
    which is so unless its config said "kind_folders": false (#201)."""
    return _folder_key(output_dir) not in _FLAT


def bind(spec) -> None:
    """Attach this process's AppSpec. Called once by the app's storage shim."""
    global _SPEC, _CONFIG_READ, _CONFIG_GIVEN
    _SPEC = spec
    # A documents folder belongs to the config load_config reads next, and
    # so does the file a sign-in asks about.
    _DOCUMENTS.clear()
    _ACCOUNT_DOCUMENTS.clear()
    _FLAT.clear()
    from . import naming
    naming.set_account_aliases({})
    naming.set_kind_aliases({})
    naming.set_kind_filename_patterns({})
    _CONFIG_READ = _CONFIG_GIVEN = None
    from . import receipt_pdf
    receipt_pdf.bind(spec)


def spec():
    if _SPEC is None:
        raise RuntimeError(
            "No AppSpec bound. The app's storage.py must call "
            "paperpull_core.storage.bind(SPEC) at import time.")
    return _SPEC


def config_file(path=None) -> Path:
    """The file a run reads for the config it was given (#165).

    With none it is config.json in the app's own folder. A config named by
    a path is that file, read from where the run starts, as it always was.
    Only a bare file name, config.spouse.json say, that is not in the
    folder the run starts in is the file of that name in the app's own
    folder, where every launcher keeps it, so a run started in another
    folder finds it. No other file is looked for, so a name with a folder
    in it, or one that is in the folder the run starts in, never reads a
    file other than the one named."""
    sp = spec()
    if not path:
        return sp.project_dir / "config.json"
    given = Path(path)
    if given.is_absolute() or given.exists() or len(given.parts) != 1:
        return given
    beside = sp.project_dir / given
    return beside if beside.is_file() else given


# The settings that name a folder and may be written relative to the folder
# a run starts in. documents_dir has to be a full path (set_documents_dir).
_RELATIVE_FOLDERS = ("output_dir", "profile_dir")
# What may follow a "~" that stands for the home folder.
_AFTER_HOME = ("", "/", "\\") if os.name == "nt" else ("", "/")


def with_home(value):
    """A folder setting as a run reads it, with a "~" at its start read as
    the home folder of whoever runs it (#166), USERPROFILE on Windows and
    HOME on macOS and Linux. That is "~" alone or followed by a separator,
    "~/Documents/Statements" say. A name that only starts with "~" is a
    folder of that name, since to some programs "~name" is another
    person's home folder, which Windows can only guess at, and a folder
    meant to be in the install must never be put there. Anything else, a
    value that is not text included, comes back as it is. The control
    panel reads a setting the same way (server_mode.with_home)."""
    if not isinstance(value, str) or value[:1] != "~" or value[1:2] not in _AFTER_HOME:
        return value
    home = os.path.expanduser(value)
    return value if home == value else os.path.normpath(home)


def _started_in(folder) -> bool:
    """Whether this process's working folder is `folder`, however either is
    reached, a link or a junction on the way included."""
    try:
        here = os.getcwd()
    except OSError:
        return False
    try:
        return os.path.samefile(here, str(folder))
    except OSError:
        return os.path.normcase(os.path.realpath(here)) == \
            os.path.normcase(os.path.realpath(str(folder)))


def start_in_config_folder(cfg: dict, path) -> None:
    """Move a run started neither in the app's folder nor in its config's
    folder into the config's folder, when the config names a folder
    relative to where the run starts (#165, #166).

    Every launcher starts a run in the app's own folder. The control panel
    does, paperpull and paperpull.bat do, login.bat and login.command do,
    and so does the panel on PaperPull Server. A relative folder has always
    been read from there, and the paths a run records in progress.json and
    its index are relative to it, which is what lets an install be moved
    and lets a record saved before be told apart from the copy a Download
    again saves (saved_copy). So such a run keeps each setting exactly as
    it is written, and every path it records and compares reads as it
    always has. A run started in any other folder, a shell in the folder
    that holds the installs say, read "." as that folder, and made Logs,
    Backups and a folder of each kind there, with a browser profile nobody
    had signed in to. From 0.62.0 such a run read the folders from the
    config's folder by writing each out in full, so every path it recorded
    was a full path, and a path recorded before was looked for in the
    folder it started in, where no file is. A copy put aside for review
    that was there was then taken for one that was not, and downloaded
    again. Such a run now works in the folder its config is in, as a
    launcher would have started it, keeps each setting as written, and
    reads and records every path exactly as a launcher's run does."""
    base = Path(os.path.abspath(str(path))).parent
    if not isinstance(cfg, dict) or _started_in(spec().project_dir) or _started_in(base):
        return
    if not any(isinstance(value, str) and value.strip() and not Path(value).is_absolute()
               for value in (cfg.get(key) for key in _RELATIVE_FOLDERS)):
        return
    try:
        os.chdir(str(base))
    except OSError as e:
        raise SystemExit(
            "%s names its folders from the folder it is in, %s, and this run cannot work "
            "there (%s), so it stopped before doing anything. Start it in that folder, as "
            "the control panel does." % (Path(path).name, base, e))


def _stop_for_history_in_a_tilde_folder(written, cfg: dict, path) -> None:
    """Stop a run whose output_dir starts with "~" while the record of what
    it downloaded is still in the folder named "~" that 0.65.0 and before
    made of it (#166). They read "~/Documents/Statements" as a folder named
    "~" in the install, in the config's folder for a run started elsewhere
    since 0.62.0, and in the folder a run started in before that, and kept
    progress.json there. Read now as the home folder, the run would find no
    record there and download the whole history a second time.

    The way on is to write the old folder's full path. Moving it would not
    do, since a document put aside for review is recorded by the path it
    was saved at, "~/Documents/Statements/Manual Review/..." from the
    install, and counts as done only while a file is there, so every one of
    them would download again. Nothing is moved for the person, and a
    record in the home folder too does not let the run go on, since which
    record to keep is theirs to say."""
    if not written:
        return
    home = Path(cfg["output_dir"])
    bases = [Path(path).parent]
    try:
        bases.append(Path.cwd())
    except OSError:
        pass
    bases.append(Path(spec().project_dir))
    looked = set()
    for base in bases:
        old = Path(os.path.normpath(os.path.join(str(base), written)))
        if os.path.normcase(str(old)) in looked:
            continue
        looked.add(os.path.normcase(str(old)))
        if (old / "progress.json").is_file():
            also = ""
            if (home / "progress.json").exists():
                also = (" Your home folder holds a record too. If that one is the one to "
                        "keep, write its full path, %s, instead." % one_line(home))
            raise SystemExit(
                "output_dir in %s is written as %s, which PaperPull now reads as a "
                "folder in your home folder, %s. Until now it was read as a folder named "
                "~ in %s, and the record of what was downloaded is there, so this run "
                "stopped before downloading anything again. Write output_dir as the full "
                "path of that folder, %s, and run again. Leave the folder where it is, "
                "since the documents put aside for review are recorded there.%s"
                % (Path(path).name, one_line(written), one_line(home), one_line(base),
                   one_line(old), also))


def _given(path) -> str:
    return os.path.normpath(str(path)) if path else ""


def _file_given(path) -> Path:
    """The config file a run was given as `path`. The one load_config read,
    when it was given that very path, since a run started elsewhere works
    in its config's folder once it is read (start_in_config_folder), and a
    path given from where it started names another file from there. Any
    other is looked for as load_config looks for one (config_file)."""
    if _CONFIG_READ is not None and _given(path) == _CONFIG_GIVEN:
        return _CONFIG_READ
    return config_file(path)


def load_config(path: Optional[Path] = None) -> dict:
    """Read config.json and fill in this provider's defaults."""
    sp = spec()
    given = _given(path)
    path = config_file(path)
    if not path.exists():
        copy_cmd = ("copy config.example.json config.json"
                    if sys.platform == "win32"
                    else "cp config.example.json config.json")
        lines = ["No config file at " + one_line(path) + "."]
        if (sp.project_dir / "config.example.json").exists():
            lines += ["Create one from the template, then edit the paths in it:",
                      "    " + copy_cmd]
        lines += ["This file holds your own folders, port and settings, which is",
                  "why it is not shipped and never committed."]
        raise SystemExit("\n".join(lines))
    try:
        # utf-8-sig: a config saved from Notepad carries a BOM
        with open(path, "r", encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except json.JSONDecodeError as e:
        raise SystemExit(
            one_line(path) + " is not valid JSON: " + str(e) + "\n"
            "Open it and fix the syntax - a trailing comma is the usual cause.")
    # A folder written from the home folder, "~/Documents/Statements" say, is
    # read as that folder before anything judges or prints it (#166).
    home_written = None
    if isinstance(cfg, dict):
        set_private_words([])
        set_owner_words(cfg.get("owner"))
        for key in _NAMED_SETTINGS:
            if key in cfg:
                read = with_home(cfg[key])
                if key == "output_dir" and isinstance(cfg[key], str) and read != cfg[key]:
                    home_written = cfg[key]
                cfg[key] = read
        if isinstance(cfg.get("account_documents_dirs"), dict):
            cfg["account_documents_dirs"] = {
                k: with_home(v) if isinstance(v, str) else v
                for k, v in cfg["account_documents_dirs"].items()
            }
    held = _not_on_one_line(cfg, path)
    if held:
        raise SystemExit(
            "%s, so this run stopped before doing anything. A run prints its folders "
            "and names, and the control panel reads what it prints line by line, so a "
            "name has to be one line of plain text. Rename it, or change the setting, "
            "and run again." % held)
    # Named in full first, since the run may move to another folder, and
    # before the server's checks, so they judge the folders the run uses.
    path = Path(path).absolute()
    _stop_for_history_in_a_tilde_folder(home_written, cfg, path)
    start_in_config_folder(cfg, path)
    if os.environ.get("PAPERPULL_SERVER") == "1":
        hold_to_the_server(cfg, path)
        refuse_links_out(cfg["output_dir"], path)
        if cfg.get("documents_dir"):
            refuse_links_out(cfg["documents_dir"], path,
                             every_folder=cfg.get("kind_folders", True) is False)
        for acc_dir in (cfg.get("account_documents_dirs") or {}).values():
            if isinstance(acc_dir, str) and acc_dir:
                refuse_links_out(acc_dir, path,
                                 every_folder=cfg.get("kind_folders", True) is False)
    cfg.setdefault("output_dir", str(Path.home() / "Downloads" / sp.provider))
    cfg.setdefault("min_pdf_bytes", 3000)
    cfg.setdefault("max_path_length", 240)
    cfg.setdefault("delay_min_seconds", 2.0)
    cfg.setdefault("delay_max_seconds", 4.0)
    cfg.setdefault("profile_dir", str(sp.project_dir / f"{sp.slug}-browser-profile"))
    cfg.setdefault("owner", "")
    cfg.setdefault("owner_in_filename", False)
    # Which browser to sign in with.
    #   auto      use a Chromium-based browser you already have, and offer to
    #             download a private copy only if there is none
    #   installed only one you already have, never download anything
    #   bundled   only this tool's own private copy, never touch yours
    #   edge, chrome, brave, vivaldi or opera
    #             only that brand as installed here, on a profile folder of
    #             its own beside profile_dir, and never a download (#222)
    # Any case is taken. Anything else is refused at sign-in with this list.
    # Whichever is used gets its OWN profile folder, so an everyday browser's
    # history, extensions and logins are never read or altered.
    cfg.setdefault("browser", "auto")
    for key, value in sp.config_defaults.items():
        cfg.setdefault(key, value)
    if os.environ.get("PAPERPULL_UBUNTU_CDP") == "1":
        from . import browser, ubuntu
        if ubuntu.installed():
            port = ubuntu.cdp_port(cfg.get("cdp_url"))
            profile = browser.brand_profile(Path(path.parent, cfg["profile_dir"]), "chrome")
            session = ubuntu.cdp_session(profile, port) if port else None
            if not session:
                raise SystemExit(ubuntu.OTHER_WINDOW)
            cfg["cdp_url"] = session
    # How files are named (#50). Read here because every app loads its
    # config before it names anything, so no app has to remember to.
    set_filename_patterns(cfg)
    # Where documents go (#102), read here for the same reason.
    set_documents_dir(cfg, path)
    set_account_documents_dirs(cfg, path)
    # Whether they go into a folder of their kind there (#201), which
    # depends on both of the above.
    set_kind_folders(cfg, path)
    # What {account} renders for each account (#281).
    set_account_aliases(cfg, path)
    # And what {kind} renders for each kind (#300).
    set_kind_aliases(cfg, path)
    # Optional per-kind filename pattern overrides (#340), which depends on
    # kind_folders so fixed folders are refused when kind_folders is true.
    set_kind_filename_patterns(cfg, path)
    global _CONFIG_READ, _CONFIG_GIVEN
    _CONFIG_READ, _CONFIG_GIVEN = path, given
    return cfg


def config_read() -> Optional[Path]:
    """The config file load_config last read, or None before it has."""
    return _CONFIG_READ


# The settings that name a folder, which a run prints and puts in the paths
# it prints. account_labels, the name a person gave each account, is looked
# through as well, since it goes into what a run says of each document.
# owner is not, since no run prints it (a name typed at the prompt is one
# line), and the control panel writes it from what a person types.
_NAMED_SETTINGS = ("output_dir", "profile_dir", "documents_dir")


def _not_on_one_line(cfg, path) -> str:
    """What in a config, or in the path it was read from, cannot be shown on
    one line of a run's output, said with each such character escaped, or ""
    when every name in it can.

    Linux and macOS take a line break in a file or folder name, and a JSON
    setting can hold one, so a config named config.<line break>... or a
    folder holding one would print a line of the run's output that the run
    never wrote. Every app reads its config here before it prints a path,
    and every path it prints is built from these and from names it made
    itself (sanitize_component takes control characters out of those), so
    they are refused here once, rather than escaped at every print."""
    where = Path(path).absolute()
    if not on_one_line(where):
        return "The config file's path, %s, %s" % (one_line(where), _held(where))
    if not isinstance(cfg, dict):
        return ""
    name = one_line(where.name)
    for key in _NAMED_SETTINGS:
        value = cfg.get(key)
        if isinstance(value, str) and not on_one_line(value):
            return "%s in %s, %s, %s" % (key, name, one_line(value), _held(value))
    labels = cfg.get("account_labels")
    if isinstance(labels, dict):
        for key, value in labels.items():
            if not (on_one_line(key) and (not isinstance(value, str) or on_one_line(value))):
                said = "%s: %s" % (key, value)
                return "account_labels in %s %s, in %s" % (name, _held(said), one_line(said))
    acc_dirs = cfg.get("account_documents_dirs")
    if isinstance(acc_dirs, dict):
        for key, value in acc_dirs.items():
            if not (on_one_line(key) and (not isinstance(value, str) or on_one_line(value))):
                said = "%s: %s" % (key, value)
                return "account_documents_dirs in %s %s, in %s" % (name, _held(said), one_line(said))
    aliases = cfg.get("account_aliases")
    if isinstance(aliases, dict):
        # Said by its place, never by the account's name or its alias (#281).
        for n, (key, value) in enumerate(aliases.items(), 1):
            for text in (key, value):
                if isinstance(text, str) and not on_one_line(text):
                    return "Entry %d of account_aliases in %s %s" % (n, name, _held(text))
    for setting in ("kind_aliases", "shared_kind_aliases"):
        kinds = cfg.get(setting)
        if not isinstance(kinds, dict):
            continue
        for n, (key, value) in enumerate(kinds.items(), 1):
            for text in (key, value):
                if isinstance(text, str) and not on_one_line(text):
                    return "Entry %d of %s in %s %s" % (n, setting, name, _held(text))
    return ""


def _held(text) -> str:
    """What keeps text off one line, for _not_on_one_line to say. A name on
    Linux that is not UTF-8 is read with half of a character for each byte
    UTF-8 does not take, and a run can neither print such a name under the
    control panel, which runs it with PYTHONIOENCODING=utf-8, nor keep it
    in its records, where progress.json and the index CSV make each half
    whole as U+FFFD and so name a file that is not there. So it is refused
    too, and said for what it is."""
    text = str(text)
    if on_one_line("".join(c for c in text if not 0xD800 <= ord(c) <= 0xDFFF)):
        return ("holds a name that is not UTF-8 text, which a run can neither print nor keep "
                "in its records")
    return "holds a line break or another control character"


def _in_a_kept_folder(docs: str, out: str) -> bool:
    """Whether a folder is inside the output folder's Manual Review, Logs,
    Diagnostics or Backups, or a hidden folder of it, a browser's download
    folder among them."""
    try:
        parts = Path(os.path.realpath(docs)).relative_to(os.path.realpath(out)).parts
    except ValueError:
        return False
    kept = {f.name.lower() for f in INFRASTRUCTURE_FOLDERS}
    return bool(parts) and (parts[0].lower() in kept or parts[0].startswith("."))


def _check_candidate_folder(raw, profiles: list, out: str) -> Tuple[str, str]:
    """Validate a candidate documents folder path. Returns (normalized_path, why_refused)."""
    why = ""
    if not isinstance(raw, str) or not raw.strip():
        why = "it is not a folder's path"
        return "", why
    if not Path(raw.strip()).is_absolute():
        why = ("it is not a full path, starting with a drive or a /, or a folder in your "
               "home folder, starting with ~/")
        return "", why
    docs = os.path.normpath(raw.strip())
    if any(_inside(docs, held) or _inside(held, docs) for held in profiles):
        why = ("it is the browser profile, inside it or around it, and documents are "
               "never kept with a signed-in profile")
    elif _inside(out, docs) and not _inside(docs, out):
        why = ("it holds the output folder, whose records and Manual Review would then "
               "sit in it")
    elif _in_a_kept_folder(docs, out):
        why = ("it is inside the output folder's Manual Review, Logs, Diagnostics, "
               "Backups or a hidden folder, which hold no document that passed its check")
    return (docs if not why else ""), why


def set_documents_dir(cfg: dict, path) -> str:
    """Take the documents folder a config names, for the Paths built from
    its output_dir, and return it, "" for the output folder itself (#102).

    It has to be an absolute path, a folder of its own. One that is not
    text or not absolute, that is a browser profile, is inside one or holds
    one, or that holds the output folder, is reported once and documents
    stay in the output folder as they always did, since a typo in a setting must never send documents
    somewhere nobody meant, and must never be the reason a run stops. On
    PaperPull Server hold_to_the_server has already held it inside the data
    folder. The config in memory is given the folder as it is used."""
    raw = cfg.get("documents_dir")
    if raw is None or raw == "":
        _DOCUMENTS[_folder_key(cfg["output_dir"])] = ""
        return ""
    name = Path(path).name if path else "config.json"
    profile = str(cfg.get("profile_dir") or "")
    out = str(cfg["output_dir"])
    from .browser import profile_folders
    try:
        profiles = profile_folders(profile) if profile else []
    except (OSError, RuntimeError, ValueError):
        profiles = [profile]
    docs, why = _check_candidate_folder(raw, profiles, out)
    if why:
        print("The documents folder in %s is not used, since %s, so documents go to the "
              "output folder as before." % (name, why), flush=True)
        docs = ""
    cfg["documents_dir"] = docs
    _DOCUMENTS[_folder_key(cfg["output_dir"])] = docs
    return docs


def set_account_documents_dirs(cfg: dict, path) -> Dict[str, str]:
    """Take the account documents folders a config names (#201), for the
    Paths built from its output_dir, and return them by account name.

    Each folder is held to documents_dir's own rules, a full path that is
    no browser profile, holds no output folder and is in none of its kept
    folders. It may not sit inside the documents folder or another entry's
    folder, or hold one, since a file there would be in two accounts'
    folders at once. Several accounts may name one folder. Without kind
    folders it may not be the output folder itself either, where its
    documents would sit loose beside the run's records. The map is used
    only beside a documents folder of the account's own, which is where
    every account it leaves out goes. An entry not used is said by its
    place in the map and never by the account's name, which is the
    person's own, and its account's documents go to the documents folder
    as before."""
    raw = cfg.get("account_documents_dirs")
    key = _folder_key(cfg["output_dir"])
    _ACCOUNT_DOCUMENTS[key] = {}
    name = Path(path).name if path else "config.json"
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        print("The account documents folders in %s are not used, since they are not a "
              "mapping of account names to folders." % name, flush=True)
        cfg.pop("account_documents_dirs", None)
        return {}
    if not raw:
        return {}
    docs_dir = _DOCUMENTS.get(key, "")
    if not docs_dir:
        print("The %d folder(s) in account_documents_dirs in %s are not used, since "
              "documents_dir names no documents folder of this account's own, so every "
              "document goes where it went before. Set documents_dir as well, for the "
              "accounts the map leaves out." % (len(raw), name), flush=True)
        cfg["account_documents_dirs"] = {}
        return {}
    profile = str(cfg.get("profile_dir") or "")
    out = str(cfg["output_dir"])
    flat = cfg.get("kind_folders", True) is False
    from .browser import profile_folders
    try:
        profiles = profile_folders(profile) if profile else []
    except (OSError, RuntimeError, ValueError):
        profiles = [profile]
    cleaned: Dict[str, str] = {}
    for n, (acc, folder) in enumerate(raw.items(), 1):
        why = ""
        if not isinstance(acc, str) or not acc.strip():
            why = "it names no account"
        else:
            docs, why = _check_candidate_folder(
                with_home(folder) if isinstance(folder, str) else folder, profiles, out)
        if not why and _folder_key(docs) != _folder_key(docs_dir) and (
                _inside(docs, docs_dir) or _inside(docs_dir, docs)):
            why = ("it is inside the documents folder or holds it, and a document there "
                   "would be in two accounts' folders at once")
        if not why:
            for kept in cleaned.values():
                if _folder_key(docs) != _folder_key(kept) and (
                        _inside(docs, kept) or _inside(kept, docs)):
                    why = ("it is inside the folder of an entry before it or holds it, and "
                           "a document there would be in two accounts' folders at once")
                    break
        if not why and flat and _same_folder(docs, cfg["output_dir"]):
            why = ("it is the output folder, and with kind_folders false its documents "
                   "would sit loose beside this run's records")
        if why:
            print("Entry %d of account_documents_dirs in %s is not used, since %s, so that "
                  "account's documents go to the documents folder as before."
                  % (n, name, why), flush=True)
            continue
        cleaned[account_name(acc)] = docs
    cfg["account_documents_dirs"] = cleaned
    _ACCOUNT_DOCUMENTS[key] = cleaned
    return cleaned


def set_account_aliases(cfg: dict, path) -> Dict[str, str]:
    """Take the names a config's account_aliases gives its accounts for
    {account} (#281), and return them by account name.

    The map is used whole or not at all (naming.read_account_aliases). One
    that cannot be used stops a run that may save or move a document, as a
    refused kind_folders does, since a run that left an entry out would
    file that account's new documents under its old name while Rename
    moved the ones before it under the new one. A run that saves and moves
    nothing, Login or the Support report, goes on without the map and says
    so. An entry is said by its place in the map, never by the account's
    name or its alias, which are the person's own."""
    from . import naming
    naming.set_account_aliases({})
    raw = cfg.get(naming.ALIASES_KEY)
    aliases, entry, why = naming.read_account_aliases(raw)
    if why:
        name = Path(path).name if path else "config.json"
        which = ("Entry %d of account_aliases in %s" % (entry, name) if entry
                 else "account_aliases in %s" % name)
        _refused(
            "%s cannot be used, since %s. This run stopped before saving or moving "
            "anything, so no file is named by part of the map. Change the entry, or take "
            "it out, and run again." % (which, why),
            "%s cannot be used, since %s" % (which, why))
        aliases = {}
    if raw is not None:
        cfg[naming.ALIASES_KEY] = dict(aliases)
    naming.set_account_aliases(aliases)
    return dict(aliases)


def set_kind_aliases(cfg: dict, path) -> Dict[str, str]:
    """Take the names a config's kind_aliases gives the kinds {kind}
    renders (#300), and return them by kind, compared without case. With
    no map of its own a config uses its shared_kind_aliases, the names set
    once for every provider (naming.kind_aliases_of).

    Used whole or not at all (naming.read_kind_aliases), and a map that
    cannot be used stops a run that may save or move a document, as a
    refused account_aliases does, for the same reason: new documents and
    the ones Rename moved would carry two names for one kind."""
    from . import naming
    naming.set_kind_aliases({})
    key, raw = naming.kind_aliases_of(cfg)
    kinds, entry, why = naming.read_kind_aliases(raw)
    if why:
        name = Path(path).name if path else "config.json"
        which = ("Entry %d of %s in %s" % (entry, key, name) if entry
                 else "%s in %s" % (key, name))
        _refused(
            "%s cannot be used, since %s. This run stopped before saving or moving "
            "anything, so no file is named by part of the map. Change the entry, or take "
            "it out, and run again." % (which, why),
            "%s cannot be used, since %s" % (which, why))
        kinds = {}
    if raw is not None:
        cfg[key] = dict(raw) if not why and isinstance(raw, dict) else {}
    naming.set_kind_aliases(kinds)
    return dict(kinds)


def set_kind_filename_patterns(cfg: dict, path) -> Dict[str, str]:
    """Take a config's kind_filename_patterns (#340) and return them by kind,
    compared without case and around spaces.

    Used whole or not at all (naming.read_kind_filename_patterns), and a map
    that cannot be used stops a run that may save or move a document, as a
    refused kind_aliases does. Fixed-text folders are allowed only when
    kind_folders is false for this output folder, because when kind_folders
    is true each document is already filed inside its kind's folder."""
    from . import naming
    naming.set_kind_filename_patterns({})
    raw = cfg.get(naming.KIND_FILENAME_PATTERNS_KEY)
    if raw is not None and raw != {} and _SPEC is not None:
        need = fields_telling_kinds_apart()
        if spec().kind == RECEIPT or need is None or any(f != "kind" for f in need):
            name = Path(path).name if path else "config.json"
            _refused(
                "kind_filename_patterns in %s cannot be used for %s, because this app "
                "needs more than {kind} to tell its documents apart (or files some kinds "
                "by folder name rather than by a record's category). This run stopped "
                "before saving or moving anything. Take kind_filename_patterns out, and "
                "run again." % (name, spec().provider),
                "kind_filename_patterns in %s cannot be used for %s" % (name, spec().provider))
            cfg[naming.KIND_FILENAME_PATTERNS_KEY] = {}
            naming.set_kind_filename_patterns({})
            return {}
    allow_fixed = not kind_folders_for(cfg.get("output_dir") or ".")
    patterns, entry, why = naming.read_kind_filename_patterns(
        raw, allow_fixed_folders=allow_fixed)
    if not why and allow_fixed and patterns:
        need = fields_telling_kinds_apart() or []
        if need:
            for idx, (raw_key, _) in enumerate(raw.items(), 1):
                kind_key = naming._kind_key(raw_key)
                pat = patterns[kind_key]
                missing = [f for f in need if not pattern_shows(pat, f)]
                if missing:
                    entry = idx
                    why = (
                        "with kind_folders false it does not carry %s, which %s needs "
                        "so two kinds cannot want the same file name"
                        % (_listed_kinds(["{%s}" % f for f in need]), spec().provider)
                    )
                    break
    if why:
        name = Path(path).name if path else "config.json"
        which = ("Entry %d of kind_filename_patterns in %s" % (entry, name) if entry
                 else "kind_filename_patterns in %s" % name)
        _refused(
            "%s cannot be used, since %s. This run stopped before saving or moving "
            "anything, so no file is named by part of the map. Change the entry, or take "
            "it out, and run again." % (which, why),
            "%s cannot be used, since %s" % (which, why))
        patterns = {}
    if raw is not None:
        cfg[naming.KIND_FILENAME_PATTERNS_KEY] = (
            dict(raw) if not why and isinstance(raw, dict) else {})
    naming.set_kind_filename_patterns(patterns)
    return dict(patterns)


def unmatched_account_aliases(records) -> Tuple[int, int]:
    """How many entries of account_aliases (#281) name no account among
    `records`, the records an app's listing keeps, and how many entries
    there are. An entry matching none is most often an account the site
    has renamed, whose files would quietly carry the site's new name."""
    from . import naming
    aliases = naming.account_aliases()
    if not aliases:
        return 0, 0
    listed = account_names(records)
    return sum(1 for account in aliases if account not in listed), len(aliases)


def aliases_on_unaliased_accounts(records) -> int:
    """How many aliases in account_aliases (#281) are, without regard to
    capitals, the name the site gives an account among `records` that has
    no alias of its own. Its files and the aliased account's would share a
    folder. Every file keeps a name of its own there (unique_path) and
    Rename follows each record, so nothing is lost, but it is the merging
    of two accounts the map itself is refused for. load_config cannot see
    the listed accounts, so a listing says it."""
    from . import naming
    aliases = naming.account_aliases()
    if not aliases:
        return 0
    bare = {name.casefold() for name in account_names(records) if name not in aliases}
    return sum(1 for alias in aliases.values() if alias.casefold() in bare)


def unaliased_new_accounts(new) -> int:
    """How many of the account names `new`, each listed for the first time,
    account_aliases (#281) does not name, or 0 when there is no map."""
    from . import naming
    aliases = naming.account_aliases()
    if not aliases:
        return 0
    return sum(1 for name in (new or ()) if account_name(name) not in aliases)


# A record's list of the other accounts its one document was listed under,
# as a combined statement a bank lists under each account it covers (Bank
# of America, PR #288). The record is kept under its first account, and
# these are listed accounts too.
SHARED_WITH = "shared_with"

# A digest of a provider's id for a document, which tools/migrate.py's
# --minimal carries in place of the id for a provider that compares ids
# alone (Bank of America, PR #288), since nothing shows such an id carries
# no account's digits. The same id always gives the same digest, and the
# digest gives back nothing of the id.
DOCUMENT_DIGEST = "document_digest"


def document_digest(document_id) -> str:
    """The digest of a document's id, "" for no id."""
    if not isinstance(document_id, str) or not document_id:
        return ""
    import hashlib
    text = "paperpull document id\0" + whole_characters(document_id)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def named_document_id(document_id) -> str:
    """A provider's document ID in a filename record with no progress key."""
    if not isinstance(document_id, str) or not document_id:
        return ""
    return document_digest("id\0" + document_id)


def account_names(records) -> set:
    """The account names of `records`, as the account map compares them,
    each once, records of no account left out. The accounts a record's
    document was also listed under (SHARED_WITH) are names listed too."""
    names = set()
    for record in records:
        if not isinstance(record, dict):
            continue
        also = record.get(SHARED_WITH)
        for raw in [record.get("account")] + (list(also) if isinstance(also, list) else []):
            if isinstance(raw, str):
                name = account_name(raw)
                if name:
                    names.add(name)
    return names


def unmapped_new_accounts(paths, new) -> int:
    """How many of the account names `new` the account map (#201) does not
    name, or 0 when there is no map."""
    mapped = getattr(paths, "account_documents", None) or {}
    if not mapped:
        return 0
    return sum(1 for name in (new or ()) if account_name(name) not in mapped)


def unmatched_account_folders(paths, records) -> Tuple[int, int]:
    """How many entries of the account map (#201) name no account among
    `records`, the records an app's listing keeps, and how many entries
    there are. An entry matching none is most often an account the site
    has renamed, whose documents would quietly go to the documents folder
    again."""
    mapped = getattr(paths, "account_documents", None) or {}
    if not mapped:
        return 0, 0
    listed = account_names(records)
    return sum(1 for account in mapped if account not in listed), len(mapped)


def _kinds_filed() -> List[str]:
    """The folders of a kind this app files documents in, by name: every
    folder it declares but Manual Review, Logs, Diagnostics and Backups."""
    return [f.name for f in spec().folders if f.attr not in _KEPT_WITH_RECORDS]


def fields_telling_kinds_apart(app_spec=None) -> Optional[List[str]]:
    """The fields a pattern needs so that documents of this app's kinds,
    sharing one folder, never want one name (#201). Empty for an app that
    files one kind. None when no field can, as for an app that files a
    kind by name rather than by routing it, Anthem's ID cards and letters,
    which no field of the record says.

    A field tells kinds apart when the folder of a document's kind follows
    from its value. A statements app routes a document by its category
    (folder_for(doc.category)) and names it passing no kind, so {kind} is
    that category. A receipts app routes by purchase type, {type}, and
    files invoices apart by their document type, {kind}. The census
    test_every_app_kind_folders.py holds every app to this."""
    sp = app_spec or spec()
    kinds = [f.attr for f in sp.folders if f.attr not in _KEPT_WITH_RECORDS]
    if len(kinds) < 2:
        return []
    routed = set(sp.routes.values()) | ({sp.default_route} if sp.default_route else set())
    if any(attr not in routed for attr in kinds):
        return None
    if sp.kind != RECEIPT:
        return ["kind"]
    invoices = sp.routes.get("invoices")
    need = ["type"] if len([a for a in kinds if a != invoices]) > 1 else []
    return need + (["kind"] if invoices in kinds else [])


def pattern_shows(pattern: str, name: str) -> bool:
    """Whether every name `pattern` builds carries the field `name`'s own
    value (#201). A field that is one of several alternatives does not, as
    {number|kind} is the number when there is one, and neither does one in
    an optional section beside another field, which drops the section when
    it is empty. The usual names never do, since under them {kind} is what
    the app passed, which for a statements app is nothing."""
    from . import naming
    if pattern in (naming.DEFAULT_RECEIPTS, naming.DEFAULT_STATEMENTS):
        return False

    def shows(nodes) -> bool:
        for node in nodes:
            if isinstance(node, naming._Field) and node.names == [name]:
                return True
            if isinstance(node, naming._Optional):
                alone = all(n.names == [name] for n in node.parts
                            if isinstance(n, naming._Field))
                if alone and shows(node.parts):
                    return True
        return False

    try:
        return shows(naming.parse(pattern))
    except naming.PatternError:
        return False


def set_kind_folders(cfg: dict, path) -> bool:
    """Take "kind_folders" from a config, for the Paths built from its
    output_dir, and return it (#201).

    true, or no setting, files each document in the folder of its kind in
    the documents folder, as always. false files it straight into the
    documents folder. That is refused, and the run stops before anything is
    saved or moved, when the setting is not true or false, when there is no
    documents folder of the account's own, since documents would then sit
    loose beside the run's records, and when the app files more than one
    kind and its names do not say which, since two kinds sharing a folder
    could want one file name. A warning would scroll past.

    A run that saves and moves no document, Login or a Support report
    (_saves_nothing), is not stopped. It goes on with documents in the
    folders of their kind, the setting not taken, and says so."""
    raw = cfg.get("kind_folders", True)
    key = _folder_key(cfg["output_dir"])
    _FLAT.discard(key)
    if raw is True:
        return True
    name = Path(path).name if path else "config.json"
    if raw is not False:
        return _refused(
            "kind_folders in %s is %s, and it has to be true or false, so this run "
            "stopped before saving or moving anything." % (name, json.dumps(raw)),
            "kind_folders in %s is %s, and it has to be true or false" % (name, json.dumps(raw)))
    docs = cfg.get("documents_dir") or ""
    # The output folder by any spelling, a link or junction to it as well,
    # where documents would sit loose beside the records all the same.
    if not docs or _folder_key(docs) == key or _same_folder(docs, cfg["output_dir"]):
        return _refused(
            "kind_folders is false in %s, which files documents straight into the "
            "documents folder, but documents_dir names no folder of its own, so they "
            "would sit loose beside this run's records. This run stopped before saving "
            "or moving anything. Set documents_dir to a full path, or take kind_folders "
            "out, and run again." % name,
            "kind_folders is false in %s, but documents_dir names no folder of its own" % name)
    kinds = _kinds_filed()
    need = fields_telling_kinds_apart()
    if need is None:
        return _refused(
            "kind_folders is false in %s, but %s files %s, and some of them by name, "
            "which no field of a file naming pattern says, not even {kind}, so they "
            "would share one folder with nothing in a file's name to say which kind it "
            "is. This run stopped before saving or moving anything. Take kind_folders "
            "out, and run again." % (name, spec().provider, _listed_kinds(kinds)),
            "kind_folders is false in %s, but %s files %s, and some of them by name, which "
            "no field of a file naming pattern says" % (name, spec().provider, _listed_kinds(kinds)))
    from . import naming
    pattern = _FILENAME_PATTERN or (naming.DEFAULT_RECEIPTS if spec().kind == RECEIPT
                                    else naming.DEFAULT_STATEMENTS)
    missing = [f for f in need if not pattern_shows(pattern, f)]
    if missing:
        return _refused(
            "kind_folders is false in %s, but %s files %s, which would then share one "
            "folder with nothing in a file's name to say which kind it is, and two of "
            "them could want the same name. This run stopped before saving or moving "
            "anything. The file naming pattern needs %s, as a folder or in the name, "
            "and not as one of a field's alternatives or in an optional section with "
            "another field. The usual names do not carry it. Change the pattern, or "
            "take kind_folders out, and run again."
            % (name, spec().provider, _listed_kinds(kinds),
               _listed_kinds(["{%s}" % f for f in need])),
            "kind_folders is false in %s, but the file naming pattern does not carry %s, "
            "which %s needs for its kinds to share one folder"
            % (name, _listed_kinds(["{%s}" % f for f in need]), spec().provider))
    _FLAT.add(key)
    return False


# The flags of a run that saves and moves no document, Login (--login, or
# --open-browser where an app opens its own sign-in window) and a Support
# report (--diagnose). --config, beside them, says whose account it is.
_SAVES_NOTHING = ("--login", "--open-browser", "--diagnose")
_BESIDE_THEM = ("--config",)


def _saves_nothing(argv=None) -> bool:
    """Whether this run, by the flags it was started with, only signs in
    or writes a Support report. Every flag has to be one of those or
    --config, given whole, so a flag beside them that could save or move a
    document, a shortened one or one not known here, has the run taken as
    one that does."""
    args = sys.argv[1:] if argv is None else argv
    flags = [a.split("=", 1)[0] for a in args if isinstance(a, str) and a.startswith("-")]
    commands = [f for f in flags if f not in _BESIDE_THEM]
    return bool(commands) and all(f in _SAVES_NOTHING for f in commands)


def _refused(stopped: str, why: str) -> bool:
    """Stop a run with `stopped`, a kind_folders setting refused, unless
    the run saves and moves no document (_saves_nothing), which goes on
    with documents in the folders of their kind and says `why` the
    setting was not taken. Returns True, kind folders kept, for that run."""
    if not _saves_nothing():
        raise SystemExit(stopped)
    print("%s, so it was not taken for this run, which saves and moves no document. "
          "A run that saves or moves documents stops until it is changed." % why)
    return True


def _listed_kinds(kinds: List[str]) -> str:
    return ", ".join(kinds[:-1]) + " and " + kinds[-1] if len(kinds) > 1 else kinds[0]


# -- PaperPull Server ----------------------------------------------------------
#
# On PaperPull Server an install's config.json lives in /data, often a shared
# folder that other people on the network can write to. Some of its
# settings decide where a run reaches outside the install. profile_dir is
# where a signed-in browser profile is kept, cdp_url is the browser a run
# drives, output_dir is where documents and records are written, and a
# provider's url_settings (UKG's base_url) are the site its signed-in
# browser is sent to. So on the server none of them is taken from the file
# on trust. output_dir is judged where the run starts, and links made
# inside that folder later are not. The desktop reads them all exactly as
# it always has.

# A cdp_url the server connects to, matched whole. A URL parser and a
# browser can read one text as two different hosts, a backslash or an @ in
# it for instance, so nothing past a scheme, a loopback name, a port and a
# plain path is taken.
_LOOPBACK_CDP = re.compile(
    r"(?:https?|wss?)://(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/-]*)?",
    re.IGNORECASE | re.ASCII)


def _provider_address(domains) -> "re.Pattern":
    """An address a url_setting may hold on the server, matched whole. It
    is https, a name of plain labels under one of the domains, and at most
    a slash after it. No port, user, path, query or fragment, since each
    is a way for a URL parser and a browser to read one text as two
    places, and an address with a path breaks the pages an app builds
    from it anyway."""
    return re.compile(
        r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:%s)/?"
        % "|".join(re.escape(d) for d in domains),
        re.IGNORECASE | re.ASCII)


def on_provider_site(address, domains) -> bool:
    """Whether a url_setting's value is an https address under one of the
    provider's own domains with nothing after the name (_provider_address).
    PaperPull Server holds every config to it before a run, and a history
    file imported on either edition is held to it before its settings are
    written (tools/migrate.py settings_to_apply)."""
    return (isinstance(address, str) and bool(domains)
            and bool(_provider_address(domains).fullmatch(address)))


def hold_to_the_server(cfg: dict, path: Path) -> None:
    """Hold a config read on PaperPull Server to the server's own places,
    from what the file itself says, before any default is filled in. The
    profile is always the one the panel gives the account, a cdp_url has
    to name a browser inside the container, output_dir has to lead inside
    the data folder, and each of the bound AppSpec's url_settings has to be
    an https address under one of the provider's own domains. SystemExit,
    before anything is opened or written, for any that does not."""
    name = Path(path).name
    profile = server_profile_dir(path)
    given = cfg.get("profile_dir")
    if given is not None and not (isinstance(given, str)
                                  and os.path.normpath(given) == os.path.normpath(profile)):
        print("%s names \"%s\" as profile_dir, but on PaperPull Server an account's "
              "signed-in browser profile is always kept on the profiles volume, "
              "so %s is used." % (name, given, profile), flush=True)
    cfg["profile_dir"] = profile

    cdp = cfg.get("cdp_url")
    if cdp and not (isinstance(cdp, str) and _LOOPBACK_CDP.fullmatch(cdp)):
        raise SystemExit(
            "%s names \"%s\" as cdp_url. PaperPull Server drives only a browser inside its "
            "own container, at 127.0.0.1 or localhost, so this run stopped before "
            "connecting to anything. Someone who can write to the shared folder may have "
            "changed it. Set it back to http://127.0.0.1 and the port in this provider's "
            "config.example.json." % (name, cdp))

    # The address is not repeated in the sentence, since a provider's own
    # address can name the person's employer.
    for key, domains in getattr(_SPEC, "url_settings", {}).items():
        address = cfg.get(key)
        if address is None or address == "":
            continue
        if not on_provider_site(address, domains):
            raise SystemExit(
                "%s holds a %s that is not an https address on %s with nothing after the name, "
                "such as https://yourname.%s. On PaperPull Server a provider's address has to "
                "be on its own site, so this run stopped before opening any page. Someone who "
                "can write to the shared folder may have changed it. Open %s and set %s back "
                "to the address you sign in at."
                % (name, key, " or ".join(domains), domains[0], name, key))

    out = cfg.get("output_dir")
    if out is None:
        raise SystemExit("%s names no output_dir, and on PaperPull Server a run saves only "
                         "inside the data folder, so this run stopped before saving "
                         "anything. Set output_dir to \".\" for this provider's own folder."
                         % name)
    if not isinstance(out, str):
        raise SystemExit("output_dir in %s is not text, so this run stopped before "
                         "saving anything." % name)
    data = os.path.realpath(os.environ.get("APPS_ROOT") or "/data")
    where = os.path.realpath(out)
    if not _in_data(where, data):
        raise SystemExit(
            "%s sends this run's documents to %s, which is outside %s, the data folder, "
            "once its links are followed. On PaperPull Server a run's folder has to be "
            "inside it, so this run stopped before saving anything. Set output_dir to a "
            "folder inside %s, such as \".\" for this provider's own folder."
            % (name, where, data, data))

    # The documents folder (#102) is held the same way, never anywhere a
    # config in the shared folder says.
    docs = cfg.get("documents_dir")
    if isinstance(docs, str):
        # Judged as the run will use it (set_documents_dir).
        docs = cfg["documents_dir"] = docs.strip()
    if docs:
        if not (isinstance(docs, str) and Path(docs).is_absolute()):
            raise SystemExit("documents_dir in %s is not a full path, so this run stopped before "
                             "saving anything. Set it to a folder inside %s, or take it out."
                             % (name, data))
        where = os.path.realpath(docs)
        if not _in_data(where, data):
            raise SystemExit(
                "%s sends this run's documents to %s, which is outside %s, the data folder, "
                "once its links are followed. On PaperPull Server documents are kept only "
                "inside it, so this run stopped before saving anything. Set documents_dir to a "
                "folder inside %s, or take it out." % (name, where, data, data))

    # Each account documents folder (#201) is held to the same rules.
    acc_dirs = cfg.get("account_documents_dirs")
    if isinstance(acc_dirs, dict):
        # Named by its place in the map, never by the account's name.
        for n, acc_docs in enumerate(acc_dirs.values(), 1):
            if isinstance(acc_docs, str):
                acc_docs = acc_docs.strip()
            if not acc_docs:
                continue
            if not (isinstance(acc_docs, str) and Path(acc_docs).is_absolute()):
                raise SystemExit(
                    "Entry %d of account_documents_dirs in %s is not a full path, so this run "
                    "stopped before saving anything. Set it to a folder inside %s, or take it "
                    "out." % (n, name, data))
            where = os.path.realpath(acc_docs)
            if not _in_data(where, data):
                raise SystemExit(
                    "Entry %d of account_documents_dirs in %s sends documents to %s, which is "
                    "outside %s, the data folder, once its links are followed. On PaperPull "
                    "Server documents are kept only inside it, so this run stopped before "
                    "saving anything. Set it to a folder inside %s, or take it out."
                    % (n, name, where, data, data))


def _in_data(where: str, data: str) -> bool:
    """Whether a folder, its links already followed, is the data folder or
    inside it."""
    try:
        return os.path.commonpath([os.path.normcase(where), os.path.normcase(data)]) \
            == os.path.normcase(data)
    except ValueError:
        return False


def server_profile_dir(config_path) -> str:
    """The signed-in browser profile of the account a config is for, on the
    profiles volume, named exactly as the panel names it (profile_for in
    gui/server_mode.py). That is the install's folder name for config.json,
    and "<install> - <account>" for config.<account>.json."""
    path = Path(os.path.abspath(config_path))
    install, name = path.parent.name, path.name
    if name == "config.json":
        folder = install
    elif name.startswith("config.") and name.endswith(".json") and len(name) > len("config..json"):
        folder = "%s - %s" % (install, name[len("config."):-len(".json")])
    else:
        raise SystemExit(
            "On PaperPull Server an account's settings are read only from config.json or "
            "config.<account>.json in its provider's folder, and %s is neither, so this "
            "run stopped." % name)
    return str(Path(os.environ.get("PAPERPULL_PROFILES") or "/profiles") / folder)


def refuse_links_out(output_dir: str, path: Path, every_folder: bool = False) -> None:
    """On PaperPull Server, stop a run before it writes anything when the
    folder its documents go to holds a link, file or folder, that leads
    outside the data folder. Logs, Diagnostics, Backups, Manual Review, a
    year folder or a browser's download folder left as such a link would
    have every write into it land outside, the container's settings and
    browser profiles among the places it could reach. A folder that is a
    link staying in the data folder is looked through as well, and only
    the folders the app files into are walked below the first level, so a
    virtual environment's link to the system's Python stops nothing.
    `every_folder` walks every folder below the first level too, as for a
    documents folder filed without kind folders (#201), whose first level
    is a pattern's folders, all but a virtual environment, a cache and a
    browser profile."""
    found = shared_folder.first_link_out(
        output_dir, None if every_folder else [f.name for f in spec().folders])
    if found is None:
        return
    raise SystemExit(
        "%s sends this run's documents to %s, and %s, on the way to where it writes, is a "
        "link that leads to %s, outside %s, the data folder. On PaperPull Server a run writes nothing through a "
        "link out of the data folder, so this run stopped before writing anything. Someone "
        "who can write to the shared folder may have left it there. Remove the link, and "
        "run again."
        % (Path(path).name, os.path.realpath(output_dir), found, os.path.realpath(found),
           shared_folder.data_folder()))


_FILENAME_OWNER = ""

# The file naming pattern this run uses, or "" for the default of its kind.
_FILENAME_PATTERN = ""
_PATTERN_WARNED = set()
# The account holder's name for a pattern that asks for {owner}. Under the
# default the name appears only when owner_in_filename is on, as before,
# and somebody who writes {owner} into a pattern of their own wants it.
_PATTERN_OWNER = ""


def set_filename_patterns(config: dict) -> str:
    """Choose the pattern this app names files with, from its config.

    An app's own filename_pattern wins, then the one for its kind,
    filename_pattern_receipts or filename_pattern_statements, then the
    default, which is exactly how names were built before patterns
    existed. A pattern that cannot be used is reported once and the
    default is used instead, because a typo in a setting must never be
    the reason a download run stops. Returns the pattern chosen."""
    from . import naming
    global _FILENAME_PATTERN, _PATTERN_OWNER
    _PATTERN_OWNER = str((config or {}).get("owner") or "").strip()
    receipts = spec().kind == RECEIPT if _SPEC is not None else False
    chosen = ""
    for key in ("filename_pattern",
                "filename_pattern_receipts" if receipts
                else "filename_pattern_statements"):
        value = (config or {}).get(key)
        if isinstance(value, str) and value.strip():
            chosen = value.strip()
            break
    if chosen:
        problem = naming.check(chosen)
        if problem:
            if chosen not in _PATTERN_WARNED:
                _PATTERN_WARNED.add(chosen)
                print("The file naming pattern in config.json cannot be used, "
                      "so files keep their usual names. %s" % problem)
            chosen = ""
    _FILENAME_PATTERN = chosen
    return chosen


def set_filename_owner(name: str) -> None:
    """Name that build_pdf_filename prepends (only when owner_in_filename is on;
    the app passes '' otherwise)."""
    global _FILENAME_OWNER
    _FILENAME_OWNER = (name or "").strip()


def ensure_owner(config: dict, config_path) -> dict:
    """If the account holder's name isn't set, ask once on an interactive
    console and save it back to the config, so every document this account
    downloads is associated with that person. Skipped when non-interactive."""
    if config.get("owner"):
        return config
    if not sys.stdin or not sys.stdin.isatty():
        return config
    try:
        name = input("Whose account is this? Enter the account holder's name: ").strip()
    except (EOFError, KeyboardInterrupt):
        name = ""
    if not name:
        return config
    config["owner"] = name
    set_owner_words(name)
    if _SPEC is not None:
        # The file load_config read for this name, which for a bare name
        # given to a run started in another folder is the app's own.
        config_path = _file_given(config_path)
    try:
        existing = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
        existing["owner"] = name
        if shared_folder.on_server() and shared_folder.linked(config_path):
            # Read through a link, so writing it back would copy whatever it
            # leads to into the shared folder.
            print("Your name was not saved, since the config file is a link in the shared "
                  "folder.")
            return config
        if shared_folder.on_server():
            # Replaced rather than written in place, so a link left at
            # the config's name in the shared folder is never written through.
            atomic_write_text(Path(config_path), json.dumps(existing, indent=2))
        else:
            Path(config_path).write_text(json.dumps(existing, indent=2), encoding="utf-8")
        print("Saved the account holder's name.\n")
    except Exception:
        pass
    return config


def _file_version(st):
    return st.st_ino, st.st_size, st.st_mtime_ns


_UNKNOWN_STAMP = object()


def _name_stamp(path, *, unknown=None):
    """The version of a ledger used to look up recorded names."""
    try:
        return _file_version(path.stat())
    except FileNotFoundError:
        return None
    except OSError:
        return unknown


class Paths:
    """All well-known output paths, derived from the configured output dir.

    Folders and routing come from the AppSpec, so a provider declares *what*
    it files and where, and never reimplements *how*.

    An account's documents folder (#102), documents_dir in its config, is
    where its documents go once they are saved and checked, a folder
    somebody may have another program watch. A download is written and
    checked in the output folder as it always was, in the folder of its
    kind there, and one that fails its check is put aside in Manual Review
    beside it, on the same drive. Only a document saved and checked is
    moved to the same folder of its kind in the documents folder, by the
    app's own Rename (renaming.run_for), which the control panel runs after
    each download run for what that run saved, and for what was saved
    before when the person asks. So nothing half checked and no record ever
    reaches a watched folder. The documents folder is the one load_config
    read for this output folder (documents_dir_for), so every app gets it
    from the Paths it has always built, or `documents_dir` says it. Every
    path here is what it always was, documents_dir or not.
    """

    def __init__(self, output_dir, app_spec=None, documents_dir=None, kind_folders=None,
                 account_documents_dirs=None):
        self._spec = app_spec or spec()
        self.root = Path(output_dir)
        if documents_dir is None:
            documents_dir = documents_dir_for(output_dir)
        self.documents = Path(documents_dir) if documents_dir else self.root
        # A documents folder of its own for each account the config's
        # account_documents_dirs names (#201), used only beside a documents
        # folder of the account's own, as load_config takes it. Empty, as
        # it is for every account that never set the map, every path and
        # every Move here is what it was before the map existed.
        if account_documents_dirs is None:
            account_documents_dirs = account_documents_dirs_for(output_dir)
        self.account_documents = {
            account_name(acc): Path(p) for acc, p in (account_documents_dirs or {}).items() if p
        } if _folder_key(self.documents) != _folder_key(self.root) else {}
        # Whether a document goes into the folder of its kind in the
        # documents folder, or straight into it (#201). Always into the
        # folder of its kind when the documents folder is the output
        # folder, so no document sits loose beside the run's records.
        if kind_folders is None:
            kind_folders = kind_folders_for(output_dir)
        self.kind_folders = bool(kind_folders) or (
            _folder_key(self.documents) == _folder_key(self.root))
        # Each documents folder this account's documents were moved to.
        self.documents_folders_json = self.root / DOCUMENTS_FOLDERS
        # Each of those filed without kind folders (#201).
        self.flat_documents_json = self.root / FLAT_DOCUMENTS_FOLDERS
        # What the Move filed in them (FILED_FLAT), read once when first asked.
        self.filed_flat_json = self.root / FILED_FLAT
        self._filed = None
        self._filed_roots = {}
        self._filed_unread = False
        self._to_read = False
        self._digests = {}
        for folder in self._spec.folders:
            setattr(self, folder.attr, self.root / folder.name)
        for csv_spec in self._spec.csv_files:
            name = csv_spec.filename.format(provider=self._spec.provider)
            setattr(self, csv_spec.attr, self.root / name)
        self.progress_json = self.root / "progress.json"
        self._progress = None
        self._name_claims = None
        self._name_stamps = {}
        # The key a download chose its path for, for the index row it writes.
        self._selected_names = {}
        _PATHS[_folder_key(self.root)] = self
        self.discovery_json = self.root / "discovery.json"
        # Whether the last listing was read to its end (listing.py).
        self.last_listing = self.root / "last-listing.json"
        self.run_summary = self.root / "run-summary.txt"

    def _recorded_names(self, folder: Path, owner: str, also_owned_by):
        from .renaming import recorded_names

        ledgers = []
        for csv_spec in self._spec.csv_files:
            if "PDF Full Path" in csv_spec.columns:
                path = getattr(self, csv_spec.attr)
                ledger = _LEDGERS.get(_held_key(path))
                if ledger is None:
                    ledger = CsvFile(path, csv_spec.columns)
                ledgers.append(ledger)
        progress_stamp = _name_stamp(self.progress_json)
        stamps = {self.progress_json: progress_stamp}
        for ledger in ledgers:
            for path in (ledger.path, ledger.waiting_path):
                stamps[path] = _name_stamp(path)
        claims = self._name_claims
        if claims is None or self._name_stamps != stamps:
            rows = []
            complete = True
            for ledger in ledgers:
                try:
                    rows.extend(ledger._rows_for_names())
                except (OSError, ValueError, csv.Error):
                    # Excel can deny even a read. Try again at the next
                    # lookup since unlocking a file need not change it.
                    complete = False
            records = self._progress.data if self._progress is not None else {}
            if self._progress is None or self._progress._name_stamp != progress_stamp:
                # Read the other writer's records without changing the
                # app's working copy or saving anything back to disk.
                try:
                    saved = _read_records(self.progress_json)
                    if saved is not None:
                        records = saved
                except FileNotFoundError:
                    records = {}
                except (OSError, ValueError):
                    complete = False
            claims = recorded_names(rows, records)
            self._name_claims = claims if complete else None
            self._name_stamps = stamps
        return claims.in_folder(folder, owner, also_owned_by=also_owned_by)

    def documents_for(self, account: Optional[str] = None) -> Path:
        """The documents folder for `account` (#201), or the general
        documents folder when the account is not mapped or None."""
        account = account_name(account)
        if account and account in self.account_documents:
            return self.account_documents[account]
        return self.documents

    def columns_for(self, csv_attr: str):
        for csv_spec in self._spec.csv_files:
            if csv_spec.attr == csv_attr:
                return list(csv_spec.columns)
        raise KeyError(csv_attr)

    def all_dirs(self):
        """Only the folders this provider actually fills.

        Anything else it can route to is created on demand by folder_for, so
        an empty folder never appears for a document type that cannot occur
        here."""
        return [self.root] + [getattr(self, f.attr)
                              for f in self._spec.folders if f.precreate]

    def ensure(self) -> None:
        for d in self.all_dirs():
            shared_folder.hold(d)
            d.mkdir(parents=True, exist_ok=True)
        # verify writability
        if shared_folder.on_server():
            # A name of its own, made new, since a guessable one in the
            # shared folder could be a link left there to write through.
            fd, probe = tempfile.mkstemp(dir=str(self.root), prefix=".write-probe-", suffix=".tmp")
            os.close(fd)
            os.unlink(probe)
            return
        probe = self.root / f".write-probe-{os.getpid()}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()

    @staticmethod
    def _ready(folder: Path) -> Path:
        """Create a routed folder on demand, so ensure() only has to
        pre-create the folders this provider actually fills. On PaperPull
        Server the folder is held inside the data folder first, each time,
        since a link left as it in the shared folder would be followed by
        every write into it."""
        shared_folder.hold(folder)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def folder_for(self, key: str = "", document_type: str = "") -> Path:
        """Route a document to its folder.

        `key` is a purchase type ("Online" / "In-Store") for receipt apps and
        a category ("Statement" / "Tax Document" / ...) for document apps.
        An "Invoice" document_type wins over the key when the provider
        declares an invoices folder, because that is a different KIND of
        document rather than a different place it came from.
        """
        sp = self._spec
        if document_type == "Invoice" and "invoices" in sp.routes:
            return self._ready(getattr(self, sp.routes["invoices"]))
        attr = sp.routes.get(key)
        if attr is None:
            if sp.default_route is None:
                raise KeyError(
                    f"{sp.provider}: nothing routes {key!r}; declare it in "
                    f"AppSpec.routes or set a default_route")
            attr = sp.default_route
        return self._ready(getattr(self, attr))

    def filing_folders(self) -> List[Path]:
        """Every folder a document is filed in, every folder the app
        declares but Logs, Diagnostics and Backups, which hold a run's own
        records. That is the ones routing reaches, the ones an app files in
        by name, as Anthem does its ID cards and letters, and Manual Review,
        where a file that failed its check is put aside.

        The folders of each kind in the account's documents folder, and in
        every documents folder its documents were moved to before
        (documents_roots), are filing folders too (#102), so Rename, Review
        Names and every check of a file the app holds find a document
        wherever it was moved, and after the setting changes or is cleared
        as well. With no documents folder ever used, this is what it always
        was."""
        held = [getattr(self, folder.attr) for folder in self._spec.folders
                if folder.attr not in _RECORD_FOLDERS]
        seen = {_folder_key(f) for f in held}
        used = self.documents_roots()
        roots_to_check = [self.documents] + list(self.account_documents.values()) + used
        for root in roots_to_check:
            for folder in self._routed():
                path = Path(root) / folder.name
                if _folder_key(path) not in seen:
                    seen.add(_folder_key(path))
                    held.append(path)
        # Filed with no folder of its kind, a document is in the documents
        # folder itself (#201), and so it may be in each documents folder
        # the Move filed it in that way before, whatever kind_folders says
        # now, so it is still found after the setting is taken out. Only
        # those, so an account that never used the setting holds what it
        # always held, and not every file anywhere in a folder it used.
        flat = self.flat_documents_roots(used)
        # Such a folder may be a broad one, Documents say, so a file in it is
        # held only when the Move filed it there (filed_here).
        active_roots = ([] if self.kind_folders else [self.documents] + list(self.account_documents.values()))
        flat_seen = set()
        for root in active_roots + flat:
            key = _folder_key(root)
            if key in flat_seen:
                continue
            flat_seen.add(key)
            # A kind folder can also be a flat documents folder. Keep both
            # roles so files left from either layout can still be found.
            held.append(flat_root(root, self.filed_here))
        return held

    def _routed(self):
        """The folders a document is routed to, every folder but those kept
        beside the records."""
        return [f for f in self._spec.folders if f.attr not in _KEPT_WITH_RECORDS]

    @staticmethod
    def _listed(path: Path) -> List[str]:
        """The full paths a list of documents folders names."""
        try:
            with shared_folder.open_to_read(path, "r", encoding="utf-8") as f:
                listed = json.loads(f.read())
        except (OSError, ValueError, SystemExit):
            return []
        return [item for item in (listed if isinstance(listed, list) else ())
                if isinstance(item, str) and Path(item).is_absolute()]

    def documents_roots(self) -> List[Path]:
        """Each documents folder this account's documents were moved to, as
        the Move wrote them down in documents-folders.json, a full path
        each. On PaperPull Server, where anybody on the share can edit the
        file, only one inside the data folder holding no link out of it, in
        it or in a folder of a kind in it (shared_folder.first_link_out),
        as the documents folder itself is held when a run starts. One filed
        without kind folders (#201) is walked whole, since its first level
        is a pattern's folders."""
        flat = {_folder_key(p) for p in self._listed(self.flat_documents_json)}
        roots = []
        for item in self._listed(self.documents_folders_json):
            if shared_folder.on_server() and (
                    not _in_data(os.path.realpath(item), shared_folder.data_folder())
                    or shared_folder.first_link_out(
                        item, None if _folder_key(item) in flat
                        else [f.name for f in self._routed()])):
                continue
            roots.append(Path(item))
        return roots

    def flat_documents_roots(self, roots: Optional[List[Path]] = None, *,
                             as_filed: bool = False) -> List[Path]:
        """Each documents folder of documents_roots the Move filed documents
        in without kind folders (#201), as it wrote them down in
        documents-folders-flat.json. In the order of documents_roots, the
        order each was first used in any layout, or with `as_filed` the
        order each was first filed in without kind folders, which differs
        for a folder used with kind folders first (#429)."""
        flat = {}
        for p in self._listed(self.flat_documents_json):
            flat.setdefault(_folder_key(p), len(flat))
        found = [r for r in (self.documents_roots() if roots is None else roots)
                 if _folder_key(r) in flat]
        if as_filed:
            found.sort(key=lambda r: flat[_folder_key(r)])
        return found

    def documents_moves(self, account: Optional[str] = None) -> Dict[Path, Path]:
        """Each folder of a kind a document may be in that is not where it
        belongs now, with the folder it belongs in, the same folder of its
        kind in the documents folder. That is the folders in the output
        folder and in each documents folder used before. With no documents
        folder set, it is each documents folder used before and the output
        folder, so a Move brings documents back. Empty when every document
        is where it belongs.

        Without kind folders (#201) a document belongs in the documents
        folder itself, so each folder of a kind in it moves there too.

        Given an account the map names (#201), the documents folder is that
        account's own (documents_for). Every other account, or no account,
        gets what it always got."""
        here = self.documents_for(account)
        roots = [self.root] + self.documents_roots()
        if not self.kind_folders:
            roots.append(here)
        moves = {}
        for root in roots:
            for folder in self._routed():
                source = Path(root) / folder.name
                target = here / folder.name if self.kind_folders else here
                if _folder_key(source) != _folder_key(target):
                    moves[source] = target
        if not self.kind_folders:
            # A documents folder used before that was filed without kind
            # folders has none to bring documents from, so it moves as a
            # whole, the folders of a pattern in it kept. Set back to kind
            # folders, nothing says which kind such a document is, and it
            # stays where it is, still found.
            for root in self.flat_documents_roots():
                if _folder_key(root) != _folder_key(here):
                    moves[Path(root)] = here
        return moves

    def drop_empty_kind_folders(self) -> None:
        """Take away each folder of a kind left empty in the documents
        folder, once a Move without kind folders (#201) has brought its
        documents out. Only an empty one goes, since rmdir refuses any
        other, so no file is ever removed.

        A link or a junction at a kind folder's name stays, whatever it
        leads to. Windows takes such a name away with rmdir without looking
        inside where it leads, so one a person made to a folder full of
        files would be gone."""
        if self.kind_folders:
            return
        destinations = [self.documents] + list(self.account_documents.values())
        for dest in destinations:
            for folder in self._routed():
                path = dest / folder.name
                if shared_folder._a_link_at(path):
                    continue
                try:
                    path.rmdir()
                except OSError:
                    pass

    def _read_filed(self):
        """(the (size, digest) pairs FILED_FLAT holds, whether the account's
        own records are still to be read into it, the documents folders it
        says each pair was filed in), (set(), True, {}) when it is not
        there, and None when it is there and cannot be read as written.
        Folders not written as this writes them are read as none, which
        leaves each file held and its folder read as before they were
        written down."""
        try:
            with shared_folder.open_to_read(self.filed_flat_json, "r", encoding="utf-8") as f:
                listed = whole_json(json.loads(f.read()))
        except FileNotFoundError:
            return set(), True, {}
        except (OSError, ValueError, SystemExit):
            return None
        files = listed.get("files") if isinstance(listed, dict) else None
        if not isinstance(files, list):
            return None

        def a_digest(text) -> bool:
            return isinstance(text, str) and re.fullmatch(r"[0-9a-f]{64}", text) is not None

        def a_pair(item, length) -> bool:
            return (isinstance(item, list) and len(item) == length
                    and isinstance(item[0], int) and not isinstance(item[0], bool)
                    and a_digest(item[1]))

        pairs = {(item[0], item[1]) for item in files if a_pair(item, 2)}
        roots = listed.get("roots")
        roots = {(item[0], item[1]): [r for r in item[2] if a_digest(r)]
                 for item in (roots if isinstance(roots, list) else ())
                 if a_pair(item, 3) and isinstance(item[2], list)}
        return pairs, listed.get("records_to_read") is True, {
            pair: folders for pair, folders in roots.items() if folders}

    def _digest(self, path) -> Optional[tuple]:
        """(size, SHA-256) of the plain file at `path`, or None."""
        from . import intake
        try:
            st = os.stat(path)
        except (OSError, ValueError):
            return None
        key = (_folder_key(path), st.st_size, st.st_mtime_ns)
        if key not in self._digests:
            digest = intake.sha256_of(path)
            self._digests[key] = (st.st_size, digest) if digest else None
        return self._digests[key]

    def _filed_set(self) -> set:
        """What the Move filed in a documents folder without kind folders,
        read once a run. One that cannot be read holds nothing, so nothing
        in such a folder is touched until it can be. With none written yet,
        as for documents 0.69.0 filed so, the account's own records are read
        into it (_from_records), and again on each run until every document
        they name there could be read, a folder on a drive not plugged in
        or a file synced on demand say, so none of them is left out for
        good."""
        if self._filed is not None:
            return self._filed
        read = self._read_filed()
        self._filed_unread = read is None
        if read is None:
            self._filed, self._filed_roots = set(), {}
            return self._filed
        filed, to_read, self._filed_roots = read
        whole = True
        if to_read:
            found, whole = self._from_records()
            if found - filed or whole or not os.path.lexists(self.filed_flat_json):
                try:
                    self._write_filed(filed | found, records_to_read=not whole)
                except OSError:
                    pass
            filed = filed | found
        self._to_read = to_read and not whole
        self._filed = filed
        return filed

    def filed_unreadable(self) -> bool:
        """Whether FILED_FLAT is there and cannot be read, so nothing in a
        documents folder filed without kind folders is held."""
        return os.path.lexists(self.filed_flat_json) and self._read_filed() is None

    def _from_records(self):
        """Each document the account's own records name, saved and checked,
        in a documents folder filed without kind folders, as (size, digest)
        pairs, and whether every one of them could be read. 0.69.0 filed
        documents so without writing FILED_FLAT. A record an import brought
        (imported_at) is not the account's own and is left out. The files
        named are the ones the Move takes for a record, its pdf_path, each
        invoice kept, and each other invoice its notes say was saved
        (renaming._also_saved). A file named in a documents folder that is
        not there, on a drive not plugged in say, a file that cannot be read
        and records that cannot be read each leave it not whole. A file gone
        from a folder that is there is gone, as one a person deleted is."""
        from .renaming import _also_saved
        roots = [Path(p) for p in self._listed(self.flat_documents_json)]
        if not self.kind_folders:
            roots.append(self.documents)
        real, whole = [], True
        for root in roots:
            try:
                real.append(Path(root).resolve())
            except (OSError, RuntimeError, ValueError):
                whole = False
        if not real:
            return set(), whole
        try:
            with shared_folder.open_to_read(self.progress_json, "r", encoding="utf-8") as f:
                records = whole_json(json.loads(f.read()))
        except FileNotFoundError:
            records = {}
        except (OSError, ValueError, SystemExit):
            return set(), False
        filed = set()
        for rec in records.values() if isinstance(records, dict) else ():
            if not isinstance(rec, dict) or "imported_at" in rec or not (
                    rec.get("downloaded_ok") is True
                    or rec.get("state") in ("Completed", "PDF Verified")):
                continue
            invoices = rec.get("invoices")
            named = [rec.get("pdf_path")] + [
                e.get("file") for e in (invoices if isinstance(invoices, list) else ())
                if isinstance(e, dict) and e.get("kept", True)] + _also_saved(rec)
            for text in named:
                if not isinstance(text, str) or not text.strip():
                    continue
                try:
                    if os.path.islink(text.strip()) or shared_folder._a_link_at(text.strip()):
                        continue
                    where = Path(text.strip()).resolve()
                except (OSError, RuntimeError, ValueError):
                    continue
                if set(where.parents).isdisjoint(real):
                    continue
                try:
                    there = where.is_file()
                    # Gone, as a file a person deleted is, unless the whole
                    # documents folder it is in is not there now, on a drive
                    # not plugged in say, which is read again once it is.
                    if not there and any(root in where.parents and not root.is_dir()
                                         for root in real):
                        whole = False
                except OSError:
                    # A folder this run may not search, asked again later.
                    there, whole = False, False
                if not there:
                    continue
                pair = self._digest(where)
                if pair is None:
                    whole = False
                    continue
                filed.add(pair)
        return filed, whole

    def _write_filed(self, filed: set, records_to_read: bool = False,
                     roots: Optional[dict] = None) -> None:
        """Write FILED_FLAT, with the folders it has as they were read
        unless `roots` gives them, and none of them when there are none, as
        it was always written."""
        roots = self._filed_roots if roots is None else roots
        written = {"files": [list(pair) for pair in sorted(filed)]}
        if any(roots.values()):
            written["roots"] = [[*pair, roots[pair]] for pair in sorted(roots) if roots[pair]]
        if records_to_read:
            written["records_to_read"] = True
        atomic_write_text(self.filed_flat_json, json.dumps(written, indent=1))
        self._filed_roots = {pair: list(folders) for pair, folders in roots.items() if folders}

    def _filed_to_write(self):
        """(what FILED_FLAT holds as this run read it, what it holds on disk
        now), for writing more into it. When this run's first read failed,
        a scanner holding the file say, what it read then is nothing, and
        writing that back took every document the list held out of it
        (#450). So it is read again first, and raises OSError when it still
        cannot be read, and nothing is written."""
        if self._filed_unread:
            self._filed = None
        filed = self._filed_set()
        read = None if self._filed_unread else self._read_filed()
        if read is None:
            raise OSError("%s could not be read" % self.filed_flat_json.name)
        return filed, read

    def filed_here(self, path) -> bool:
        """Whether the file at `path` is one the Move filed in a documents
        folder without kind folders, by its size and SHA-256 (FILED_FLAT)."""
        filed = self._filed_set()
        if not filed:
            return False
        pair = self._digest(path)
        return pair is not None and pair in filed

    def filed_roots(self, path) -> List[str]:
        """The documents folders written down for the file at `path`, each
        as folder_digest names it, one for each copy with its bytes the Move
        filed, or none when none was written down, as for every document an
        earlier version filed. A folder is taken for where a file is filed
        only by renaming._Homes.filing_root, which holds it to the folders
        the app knows and the file is in."""
        self._filed_set()
        if not self._filed_roots:
            return []
        pair = self._digest(path)
        return list(self._filed_roots.get(pair, ())) if pair is not None else []

    def remember_filed(self, files, leaving=()) -> list:
        """Write down each of `files` as one the Move files in a documents
        folder without kind folders, before it moves them, so each is held
        there after it moves, under any name. Raises OSError, and nothing
        is to be moved, when one cannot be read or the list cannot be read
        or written, since a file moved then would not be held there. The
        account's records still to be read into it stay so.

        `leaving` gives, for each file in turn, the documents folder written
        down for it that it is about to leave, or None. That folder is taken
        out in the same write, so from here until remember_filed_roots says
        where the file ended up, none is written down for it. A run that
        ends in between leaves its folder to be read from where it is, as
        before folders were written down, and never the folder it left.
        Returns each file's (size, digest) pair, in order, for
        remember_filed_roots.

        The folders are taken out of what the list holds on disk now, as the
        files are added to what it holds now, never out of what this run
        read when it began. Another run for the account, a Rename at the
        command line while the panel moves a download say, may have written
        one down or taken one out since, and writing this run's first
        reading back would take that one out or put it back."""
        filed, read = self._filed_to_write()
        pairs = []
        for path in files:
            pair = self._digest(path)
            if pair is None:
                raise OSError("%s could not be read" % Path(path).name)
            pairs.append(pair)
        more = set(pairs)
        roots = {pair: list(folders) for pair, folders in read[2].items()}
        for pair, folder in zip(pairs, leaving):
            key = folder_digest(folder) if folder is not None else None
            if key is not None and key in roots.get(pair, ()):
                roots[pair].remove(key)
        # Measured against what is written, which is nothing when the file
        # is not there, so a record that could not be written before is.
        if more - read[0] or roots != read[2]:
            self._write_filed(filed | read[0] | more, records_to_read=self._to_read,
                              roots=roots)
            self._filed = filed | read[0] | more
        return pairs

    def remember_filed_roots(self, pairs, folders) -> None:
        """Write down, for each of `pairs` remember_filed gave, the documents
        folder of `folders` its file is filed in now, or nothing for None.
        Said only once the file is there to stay and the index names it
        there, or for a file that never left, the folder remember_filed took
        out. A folder written down for a file that is not in it would be
        taken for where it is filed, which is worse than none (#450). Raises
        OSError when the list cannot be read or written."""
        more = [(pair, folder_digest(folder)) for pair, folder in zip(pairs, folders)
                if folder is not None]
        if not more:
            return
        # Added to the folders the list holds on disk now (remember_filed).
        filed, read = self._filed_to_write()
        roots = {pair: list(known) for pair, known in read[2].items()}
        for pair, key in more:
            roots.setdefault(pair, []).append(key)
        self._write_filed(filed | read[0], records_to_read=self._to_read, roots=roots)
        self._filed = filed | read[0]

    def remember_documents(self) -> None:
        """Write down the documents folder(s) in documents-folders.json, once
        documents are moved into it, so they are still found after the
        setting changes or is cleared."""
        destinations = [self.documents] + list(self.account_documents.values())
        for dest in destinations:
            if _folder_key(dest) == _folder_key(self.root):
                continue
            if not self.kind_folders:
                # Filed without kind folders (#201), so it is looked in as a
                # whole from now on.
                flat = self._listed(self.flat_documents_json)
                if not any(_folder_key(p) == _folder_key(dest) for p in flat):
                    atomic_write_text(self.flat_documents_json,
                                      json.dumps(flat + [str(dest)], indent=1))
            known = [str(p) for p in self.documents_roots()]
            if not any(_folder_key(p) == _folder_key(dest) for p in known):
                atomic_write_text(self.documents_folders_json,
                                  json.dumps(known + [str(dest)], indent=1))


# ---------------------------------------------------------------------------
# Windows-safe filenames
# ---------------------------------------------------------------------------

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_component(name: str, max_len: int = 120) -> str:
    """Make a single filename component safe for Windows.

    Removes forbidden characters, control characters, trailing spaces and
    periods, guards against reserved device names and empty names.
    Apostrophes (e.g. Children's Clothing) are preserved. Half of a
    character is made whole first (characters.py), as the index writes it,
    since a Mac refuses a file name holding one.
    """
    name = _INVALID_CHARS.sub("", whole_characters(name or ""))
    name = re.sub(r"\s+", " ", name).strip()
    name = name.rstrip(" .")
    if not name:
        name = "Unnamed"
    stem = name.split(".")[0].strip().upper()
    if stem in _RESERVED:
        name = f"{name} File"
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
        if not name:
            name = "Unnamed"
    return name


# ---------------------------------------------------------------------------
# How long a name and a path are
# ---------------------------------------------------------------------------

# The most bytes of UTF-8 a file's name may take. ext4 and btrfs, the file
# systems PaperPull Server runs on, and APFS on a Mac hold a name in 255
# bytes, and NTFS in 255 UTF-16 units, which a name of 255 bytes never
# passes. The 120 characters sanitize_component keeps are 360 bytes in
# Japanese, and such a name could not be saved on the Server at all.
NAME_BYTES = 255

# Whether max_path_length is measured as Windows measures a path, the whole
# of it from the drive, in UTF-16 units. Windows with long paths turned off
# refuses a path past 260 of them. Every install's output_dir is ".", so a
# path measured as written, from the install, passed at 240 and was far
# longer in full. A Mac and PaperPull Server have no such limit, and there a
# path is measured as written, as it always was, so no name changes there.
_WINDOWS_MEASURE = sys.platform == "win32"

# The part "(2 of 3)" at the end of a name, which a cut keeps, since Rename
# reads it only from there (renaming._part_of), and a file that lost it is
# renamed as though it were the whole order.
_PART_AT_END = re.compile(r" ?\(\d+ of \d+\)$", re.IGNORECASE)


def name_length(text: str) -> int:
    """How long max_path_length counts `text`. In UTF-16 units on Windows,
    where a character past the first 65536, an emoji say, is two, and in
    characters elsewhere."""
    if _WINDOWS_MEASURE:
        return len(text) + sum(1 for ch in text if ord(ch) > 0xFFFF)
    return len(text)


def path_length(path) -> int:
    """How long max_path_length counts a folder's or a file's path. On
    Windows that is the whole path, normalized as Windows reads it, so a
    second person's "../<install> - Robin" counts as the folder it names,
    and never followed through a link, since Windows counts the path it is
    handed and not where a link leads. Elsewhere the path as written."""
    text = str(path)
    if _WINDOWS_MEASURE:
        try:
            text = os.path.abspath(text)
        except (OSError, ValueError):
            pass
    return name_length(text)


def _size(text: str) -> int:
    """A name's bytes in UTF-8. Half of a character counts the three bytes
    a file system would be handed for it rather than stopping the count."""
    return len(text.encode("utf-8", "surrogatepass"))


def _cut(text: str, most: int, length) -> str:
    """The longest start of `text` that `length` counts at most `most`,
    made of whole characters."""
    if length(text) <= most:
        return text
    used = 0
    for i, ch in enumerate(text):
        used += length(ch)
        if used > most:
            return text[:i]
    return text


def _in_bytes(text: str, most: int) -> str:
    """`text` cut to `most` bytes of UTF-8 between two characters, never
    ending in a space or a dot, which Windows takes off. A part "(2 of 3)"
    at its end stays, the text before it giving way."""
    if _size(text) <= most:
        return text
    part = _PART_AT_END.search(text)
    if part and _size(part.group(0)) < most:
        head = _cut(text[:part.start()], most - _size(part.group(0)), _size).rstrip(" .")
        if head:
            return head + part.group(0)
    return _cut(text, most, _size).rstrip(" .")


# ---------------------------------------------------------------------------
# Folders from a naming pattern (#101)
# ---------------------------------------------------------------------------

# The longest a folder a pattern names may be. A file's own name keeps the
# room it needs under the path limit, three folders deep included.
FOLDER_MAX = 60


class FileName(str):
    """A document's file name, and the folders a naming pattern files it in
    (#101).

    It is the name itself, so a caller that compares it with a saved file's
    name, prints it or writes it into a record reads the name alone, as it
    always did. `folder` is the folders the pattern names, one inside the
    other with a / between them, and "" for none. unique_path and
    fitted_name file the name there, inside the folder they are handed,
    which is the folder the document is routed to. A download's name
    also carries the key it was built for, so a deleted file's name can
    go back to its document. Any change a caller
    makes to the name, a cut or an ending, gives plain text with no folder,
    and such a file is filed in the folder it was routed to, where every
    file went before a pattern could name folders."""

    folder = ""
    document_key = ""

    def __new__(cls, name: str, folder: str = ""):
        self = super().__new__(cls, name)
        self.folder = folder
        return self


class _SelectedPath(type(Path())):
    """Keep the selected name's document key when an app files it in Manual Review."""

    document_key = ""

    @property
    def name(self):
        name = FileName(super().name)
        name.document_key = self.document_key
        return name

    def with_segments(self, *segments):
        return Path(*segments)


def folder_of(filename) -> str:
    """The folders a name is filed in, as FileName.folder gives them, and ""
    for a name that is plain text."""
    return filename.folder if isinstance(filename, FileName) else ""


def _folder_name(text: str) -> str:
    """One folder a pattern names, made safe as a file name is, or "" when
    nothing is left of it, which leaves that folder out. Dots and spaces
    come off both ends, so ".." is nothing and a masked account such as
    "...1234" is not a hidden folder on a Mac."""
    cleaned = re.sub(r"\s+", " ", _INVALID_CHARS.sub("", text or "")).strip(" .")
    if not cleaned:
        return ""
    return sanitize_component(cleaned, max_len=FOLDER_MAX).strip(" .")


def account_folder_name(text: str) -> str:
    """The folder an account's documents are filed in, inside the folder of
    their kind, made safe as a folder a naming pattern names is, or "" when
    nothing is left of it. An app whose one sign-in shows several accounts
    (ING's Postbox tabs, #169) writes it into a record as account_folder,
    and build_pdf_filename puts it ahead of the pattern's own folders."""
    return _folder_name(text)


def _account_folder_of(record) -> str:
    """The record's account_folder, when it is one folder already made safe,
    else "". Read from a dict or an object, as naming.fields_of reads a
    record. Text that is not safe as it stands is not made safe here, since
    a record changed by hand must not file a document anywhere new."""
    if record is None:
        return ""
    value = record.get("account_folder") if isinstance(record, dict) \
        else getattr(record, "account_folder", None)
    if not isinstance(value, str) or not value:
        return ""
    return value if _folder_name(value) == value else ""


NAME_MAX = 120


def _name_cut(text: str) -> str:
    """sanitize_component's name, cut to NAME_MAX characters, its part
    "(2 of 3)" at the end kept as _in_bytes keeps it, the text before it
    giving way. The cut took the part off a name past 120 characters before
    the byte cut could keep it, and Rename then read invoice 2 of an order
    as the whole order (a review of 2026-11-15). A name of NAME_MAX
    characters or fewer, and one with no part, is what it always was."""
    whole = sanitize_component(text, max_len=sys.maxsize)
    if len(whole) > NAME_MAX:
        part = _PART_AT_END.search(whole)
        if part and len(part.group(0)) < NAME_MAX:
            head = whole[:part.start()][:NAME_MAX - len(part.group(0))].rstrip(" .")
            if head:
                return head + part.group(0)
    return sanitize_component(text, max_len=NAME_MAX)


def file_name_of(parts: List[str]) -> FileName:
    """A file's name and folders from the text naming.render_path gives,
    the folders first and the name last, each made safe. A folder that
    comes to nothing is left out, so a document a folder's fields say
    nothing about is filed one folder up.

    The name never starts with a dot or a space, as no folder does. A
    pattern can start with a field whose value does, American Family's
    masked account "...1234" say, and a Mac, Linux and PaperPull Server's
    share hide a file so named, and the panel's zip of what was set aside
    leaves it out. And the name fits NAME_BYTES, its part "(2 of 3)" kept.
    The File names page, a download and Rename all build a name here, so
    they give the same one."""
    *folders, name = parts or [""]
    kept = [f for f in (_folder_name(text) for text in folders) if f]
    name = _name_cut(name)
    if name.startswith("."):
        # Taken off here and never in sanitize_component, which builds the
        # keys of most apps' records, so a key stays what it was. Made safe
        # again, since what is left can be a name Windows keeps for a
        # device, CON say.
        name = sanitize_component(name.lstrip(" ."))
    return FileName(_in_bytes(name, NAME_BYTES - len(".pdf")) + ".pdf", "/".join(kept))


def _put_aside_in(directory: Path) -> bool:
    """Whether *directory* is Manual Review, where a document that failed its
    check is put aside, which stays one folder whatever a pattern names, so
    everything set aside is found in one place. Known by the name the bound
    app gives it, which is Manual Review in every app."""
    name = "Manual Review"
    if _SPEC is not None:
        try:
            name = _SPEC.folder("manual_review").name
        except KeyError:
            pass
    return Path(directory).name == name


def _same_folder(a, b) -> bool:
    """Whether two paths are one folder once the links on the way to each
    are followed, a junction to a folder and the folder say."""
    return _inside(a, b) and _inside(b, a)


def account_name(name) -> str:
    """An account's name as the account map compares it (#201), without
    the spaces around it and in one Unicode form, so a name typed with a
    composed or a decomposed accent is one name."""
    if not isinstance(name, str):
        return ""
    import unicodedata
    return unicodedata.normalize("NFC", name.strip())


def _inside(path, folder) -> bool:
    """Whether path is folder or inside it once the links on the way to
    each are followed."""
    try:
        real = os.path.normcase(os.path.realpath(path))
        home = os.path.normcase(os.path.realpath(folder))
        return os.path.commonpath([real, home]) == home
    except (OSError, ValueError):
        return False


def filing_folder(directory: Path, filename, max_path_length: int = 240) -> Path:
    """The folder *filename* is filed in, inside *directory*, the folder its
    document is routed to.

    That is *directory* itself for a name with no folder, for Manual
    Review, which stays one folder (_put_aside_in), for a name whose
    folders would leave no room for a name under max_path_length, for one
    where a file has the name of one of its folders, and for one whose
    folders lead outside *directory* once the links on the way are
    followed, a folder somebody made a link to another drive, say. A
    pattern never puts a file outside the folder it was routed to, and a
    folder it names never keeps a file from being saved. A download and
    Rename both ask here, so they agree where a file belongs."""
    directory = Path(directory)
    folder = folder_of(filename)
    if not folder or _put_aside_in(directory):
        return directory
    parts = folder.split("/")
    # Each is made safe already, which is asked again here, since a name is
    # text anybody can build, and one part that is not stays out of a path.
    if any(not part or _folder_name(part) != part for part in parts):
        return directory
    target = directory.joinpath(*parts)
    ext = os.path.splitext(filename)[1] or ".pdf"
    # Measured as the name's own room is (_free_name), so a folder kept
    # here always leaves the name room under max_path_length.
    if max_path_length - path_length(target) - 1 < len(ext) + 8:
        return directory
    at = directory
    for part in parts:
        at = at / part
        if os.path.lexists(at) and not at.is_dir():
            return directory
    if not _inside(target, directory):
        return directory
    return target


def _make_folder(folder: Path) -> bool:
    """Make a folder a pattern names, held inside the data folder first on
    PaperPull Server as every routed folder is (Paths._ready). False when it
    cannot be made, a file of its name being in the way, say."""
    shared_folder.hold(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        return False
    return folder.is_dir()


def _one_folder(a, b) -> bool:
    if Path(a) == Path(b):
        return True
    try:
        return os.path.samefile(a, b)
    except (OSError, ValueError):
        return False


def _document_kind(record, document_type: str = "") -> str:
    """The raw, un-aliased kind/category of a document being named."""
    kind = (document_type or "").strip()
    if not kind and record is not None:
        for attr in ("category", "document_type"):
            raw = record.get(attr) if isinstance(record, dict) else getattr(record, attr, None)
            if raw not in (None, ""):
                kind = str(raw).strip()
                break
    return kind


def build_pdf_filename(purchase_date: str, summary: str,
                       document_type: str = "Receipt",
                       part: Optional[tuple] = None, owner=None,
                       record=None, pattern: Optional[str] = None) -> "FileName":
    """A document's file name, from the naming pattern (#50).

    With no pattern set, the default for the app's kind, which is exactly
    YYYY-MM-DD [Owner ]<Provider> <Summary> <Receipt|Invoice>[ (i of n)].pdf
    as it always was. `record` is the app's own record, which is where a
    pattern finds fields beyond the date, the summary and the kind, such as
    an order number or an account. `pattern` is for a preview, and a run
    leaves it out and uses the one its config chose.

    The name comes back as a FileName, which is the name and carries the
    folders a pattern with a / names (#101). Handed on unchanged to
    unique_path, the file is filed in them."""
    from . import naming
    date = (purchase_date or "0000-00-00").strip()
    summary = title_case(summary or "Purchase")
    who_name = _FILENAME_OWNER if owner is None else owner
    receipts = spec().kind == RECEIPT
    kind_override = ""
    if not pattern and not receipts:
        raw_kind = _document_kind(record, document_type)
        if raw_kind:
            kind_override = naming.kind_filename_pattern_of(raw_kind)
    chosen = pattern or kind_override or _FILENAME_PATTERN or (
        naming.DEFAULT_RECEIPTS if receipts else naming.DEFAULT_STATEMENTS)
    fields = naming.fields_of(record, date=date, summary=summary,
                              kind=document_type, provider=spec().provider,
                              owner=(who_name or "").strip(), part=part,
                              receipts=receipts)
    if (chosen not in (naming.DEFAULT_RECEIPTS, naming.DEFAULT_STATEMENTS)
            and owner is None and not fields["owner"]):
        fields["owner"] = _PATTERN_OWNER
    if chosen in (naming.DEFAULT_RECEIPTS, naming.DEFAULT_STATEMENTS):
        # The default says exactly what the call said, and nothing the
        # record adds. A statements app passes no kind, and filling it
        # from the record's category would rename every statement.
        # kind_aliases renames it there too (#300), and Rename rebuilds it
        # from the kind the index row keeps, so the two agree.
        fields["kind"] = naming.kind_alias_of(document_type or "")
    # The account a record is filed under, ahead of the pattern's folders
    # (account_folder_name). A download, Rename and the Move all name a
    # file here, so they agree on its folder. No record without it changes.
    lead = _account_folder_of(record)
    try:
        name = _render_pdf_filename(chosen, fields, lead=lead)
    except naming.PatternError:
        fallback = naming.DEFAULT_RECEIPTS if receipts else naming.DEFAULT_STATEMENTS
        parts = [naming.render(fallback, fields)]
        name = file_name_of([lead] + parts if lead else parts)
    key = getattr(record, "key", None)
    if receipts and isinstance(record, dict) and fields["type"] and fields["number"]:
        key = f'{fields["type"]}:{fields["number"]}'
    name.document_key = document_digest(key)
    if not name.document_key and not receipts and isinstance(record, dict):
        name.document_key = named_document_id(record.get("document_id"))
    return name


def _render_pdf_filename(pattern: str, fields: dict, *, lead: str = "") -> FileName:
    """Render and clean the pattern's folders and name for a run or preview."""
    from . import naming
    parts = naming.render_path(pattern, fields)
    if lead:
        parts = [lead] + parts
    return file_name_of(parts)


_SMALL_WORDS = {"and", "of", "the", "a", "an", "or", "for", "in", "on", "to"}


def title_case(text: str) -> str:
    """Title-case a summary, keeping small words lowercase (except first/last)
    and preserving apostrophe forms like Children's."""
    words = (text or "").split()
    out = []
    for i, w in enumerate(words):
        lw = w.lower()
        if 0 < i < len(words) - 1 and lw in _SMALL_WORDS:
            out.append(lw)
        elif "'" in w:
            # Children's -> Children's (capitalize first letter only)
            out.append(w[0].upper() + w[1:])
        elif len(w) > 1 and w[0].islower() and w[1].isupper():
            # A name spelled with a small first letter and a capital second,
            # iCloud, iPhone, iPad, eBay. Capitalizing it made "ICloud+" and
            # "IPhone" in the Apple app's file names.
            out.append(w)
        else:
            out.append(w[:1].upper() + w[1:])
    return " ".join(out)


def _collision_name(name: str) -> str:
    """A spelling for comparing names that a download tells apart."""
    folded = name.lower()
    return unicodedata.normalize("NFC", folded) if sys.platform == "darwin" else folded


def _names_on_disk(folder: Path) -> set:
    return {_collision_name(p.name) for p in folder.iterdir()} if folder.exists() else set()


def unique_path(directory: Path, filename: str, max_path_length: int = 240,
                distinguisher: str = "", ignoring="",
                held: Optional[Iterable[str] | Callable[[str], bool]] = None,
                make: bool = True, *, owner: str = "", also_owned_by=()) -> Path:
    """Return a path in *directory* that does not collide with any existing
    file, case-insensitively. Never returns a path to an existing file.

    *directory* is the folder the document is routed to. A name carrying
    the folders a naming pattern names (FileName) is filed in them, inside
    *directory* (filing_folder), its collisions are looked for there, the
    folders count toward max_path_length, and they are made unless `make`
    is False, as Rename's preview asks. A folder that cannot be made leaves
    the file in *directory*.

    Two purchases on one day are one name, because a date and a summary are
    all most rows give. The old answer was ' (2)', which says nothing about
    which purchase it is and is not even stable, since it depends on what
    is in the folder at the moment it is written. Delete the first file and
    the next run gives that name to a different receipt.

    So when the caller knows something that tells the two apart, an order
    number or a payment id, that goes in the name instead and ' (2)' stays
    as the last resort. Nothing changes for a name that does not collide
    (#49, and the same complaint on #43).

    A download also keeps names the index or progress gives to another
    document. Pass the document's progress key as `owner` for a companion
    whose name is built as plain text. `also_owned_by` gives other progress
    keys verified to hold the same document. A set of names in `held` adds
    to the recorded names. Rename can pass its own recorded-name check.

    `ignoring` is the file being renamed, as a path, which does not stand
    in its own way in the folder it is in. Given as a name alone it is a
    name in *directory*, and it counts only when the file is filed there,
    since a file of that name in a folder a pattern names is another file."""
    base = Path(directory)
    directory = filing_folder(base, filename, max_path_length)
    if make and directory != base and not _make_folder(directory):
        directory = base
    existing = _names_on_disk(directory)
    # A file being renamed does not stand in its own way. Rename asks where a
    # file belongs while it is still there, and without this a file already
    # told apart by its order number was pushed on to " (2)".
    if isinstance(ignoring, PurePath):
        own = ignoring.name if _one_folder(ignoring.parent, directory) else ""
    else:
        own = ignoring if directory == base else ""
    existing.discard(_collision_name(own or ""))
    paths = _paths_for(base) if not callable(held) else None
    is_held = held if callable(held) else None
    if held is not None and not callable(held):
        existing.update(_collision_name(name) for name in held)
    owner = document_digest(owner) or getattr(filename, "document_key", "")
    if paths is not None:
        if not owner and isinstance(ignoring, PurePath):
            owner = paths._selected_names.get(_folder_key(ignoring), "")
        is_held = paths._recorded_names(directory, owner, also_owned_by)

    def taken(name):
        return name in existing or (is_held is not None and is_held(name))

    path = directory / _free_name(directory, filename, max_path_length, taken, distinguisher)
    if paths is not None:
        if owner:
            paths._selected_names[_folder_key(path)] = owner
            path = _SelectedPath(path)
            path.document_key = owner
        else:
            paths._selected_names.pop(_folder_key(path), None)
    return path


def refile(path: Path, directory: Path, filename, max_path_length: int = 240,
           distinguisher: str = "", *, also_owned_by=()) -> Path:
    """Move a file a run has just saved to the name `filename` gives it, in
    *directory*, the folder its document is routed to, and in the folders
    the name carries there (FileName), and return where it is.

    For an app that learns a better name once a file is saved, from what
    the PDF says. It was done by asking unique_path for a name in the
    file's own folder, which is one of a pattern's folders when the
    pattern names some, so the name's folders would have been made inside
    them again. The file does not stand in its own way, a name already its
    own leaves it where it is, and a taken name is refused as in move_new.
    A folder of a pattern's it leaves empty is taken away, and so is one
    made for it when the move is refused, whose OSError is raised."""
    if not isinstance(path, Path):
        path = Path(path)
    target = unique_path(directory, filename, max_path_length,
                         distinguisher=distinguisher, ignoring=path, also_owned_by=also_owned_by)
    if target.name == path.name and _one_folder(target.parent, path.parent):
        return path
    try:
        shared_folder.move_new(path, target, staged=False)
    except OSError:
        remove_empty(target.parent, [directory])
        raise
    remove_empty(path.parent, [directory])
    return target


def remove_empty(folder: Path, homes) -> None:
    """Take away `folder` when it holds nothing, and each folder above it
    left holding nothing, while each is inside one of `homes`, the folders
    a document is routed to, and is not one of them. A link is never taken
    away, and a folder holding anything never is, since the call that
    takes one away refuses a folder that is not empty."""
    real = []
    for home in homes:
        try:
            real.append(Path(home).resolve())
        except (OSError, RuntimeError, ValueError):
            continue
    folder = Path(folder)
    while True:
        try:
            where = folder.resolve()
        except (OSError, RuntimeError, ValueError):
            return
        inside = where not in real and not set(where.parents).isdisjoint(real)
        if not inside or shared_folder.linked(folder):
            return
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = folder.parent


def fitted_name(directory: Path, filename: str, max_path_length: int = 240) -> str:
    """*filename* as unique_path names it in *directory* when nothing there
    holds it, cut to fit max_path_length in the folder it is filed in
    (filing_folder). A download into a deep folder cuts a name so, and
    Rename has to know the name it cut to tell a file named right from one
    to rename. Raises ValueError, as unique_path does, for a folder too
    deep to file into."""
    where = filing_folder(Path(directory), filename, max_path_length)
    return _free_name(where, filename, max_path_length, lambda name: False, "")


def _free_name(directory: Path, filename: str, max_path_length: int,
               taken: Callable[[str], bool], distinguisher: str) -> str:
    """The name unique_path gives *filename* in *directory*. `taken` checks
    whether a name's comparison spelling is held there.

    It fits two limits. The room the path leaves under max_path_length,
    measured as the system measures it (path_length), takes off the end of
    the name, as it always did. And NAME_BYTES takes off the end of the
    name's own stem, a part "(2 of 3)" there kept, with what tells it apart
    and a " (2)" after it whole, so such an ending still reads as itself."""
    stem, ext = os.path.splitext(filename)

    # An empty stem used to return the DIRECTORY itself, because "dir / ''" is
    # just "dir". The caller then tried to write a PDF over its own folder. It
    # is reachable whenever a scraped title sanitizes away to nothing.
    if not stem.strip(" ."):
        stem = "document"
        if not ext:
            ext = ".pdf"

    # The room a name has is what is left after the folder and the separator.
    # A folder deep enough to leave nothing is not something a shorter filename
    # can rescue, and returning an over-long path anyway only moved the failure
    # to the write, where it surfaced as an unexplained OS error.
    room = max_path_length - path_length(directory) - 1
    if room < len(ext) + 8:
        raise ValueError(
            "%s is too deep to file into. The full path would exceed the %d "
            "character limit before a filename is added. Move the output "
            "folder somewhere shorter, or raise max_path_length in config.json."
            % (directory, max_path_length))

    def shorten(base: str, suffix: str) -> str:
        keep = room - name_length(ext) - name_length(suffix)
        return (_cut(base, keep, name_length) or base[:1]).rstrip(" .") + suffix + ext

    def named(told: str, suffix: str = "") -> str:
        """The stem with `told` and `suffix` after it and the ending, cut
        to fit both limits."""
        most = NAME_BYTES - _size(suffix + ext)
        base = _in_bytes(stem, most - _size(told)) + told
        if _size(base) > most:
            # What tells it apart is too long to be kept whole.
            base = _in_bytes(stem + told, most)
        candidate = base + suffix + ext
        if name_length(candidate) > room:
            candidate = shorten(base, suffix)
        return candidate

    candidate = named("")

    # What tells this one from the other, when the caller knows. It is
    # sanitized like any other part of a name, and it is not used when the
    # stem already carries it, which is how an app that puts the order
    # number in the summary itself avoids saying it twice.
    # sanitize_component turns an empty string into "Unnamed", which as a
    # distinguisher would tell two files apart by telling you nothing.
    raw_token = str(distinguisher or "").strip()
    token = sanitize_component(raw_token).strip(" .") if raw_token else ""
    told = ""
    if taken(_collision_name(candidate)) and token and token.lower() not in stem.lower():
        candidate = named(" " + token)
        if not taken(_collision_name(candidate)):
            return candidate
        told = " " + token

    n = 1
    while taken(_collision_name(candidate)):
        n += 1
        candidate = named(told, " (%d)" % n)
    return candidate


# ---------------------------------------------------------------------------
# Atomic writes and backups
# ---------------------------------------------------------------------------

# How long a write waits for a file another program holds, in tries this
# many seconds apart, and so does a check that the file can be written.
_LOCKED_TRIES = 30
_LOCKED_PAUSE_S = 2

# Each file this run waited for and could not write, after a write gave up
# or free_to_write found it held. The save every app makes on its way out
# tries such a file once and does not wait its minute for it again
# (JsonStore.save).
_HELD = set()

# Each file the save on the way out could not write, which report_run_result
# reads, so a run whose run state was not saved never reads as finished.
_UNSAVED = []


def unsaved_on_leaving() -> list:
    """The files the save on the way out could not write, in this run."""
    return list(_UNSAVED)


def _held_key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8", *,
                      tries: Optional[int] = None) -> Optional[tuple]:
    """Write *path* whole and return its known file version, waiting up to a minute while
    another program holds it. With `tries` of 1 it is tried once, with no
    wait and nothing said, and PermissionError says the file was held."""
    path = Path(path)
    tries = _LOCKED_TRIES if tries is None else max(1, tries)
    # The replace below never writes through a link at the name itself,
    # but a folder on the way that is a link would be followed.
    shared_folder.hold(path.parent)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        # This is the file being published even if another writer replaces
        # it again before the caller checks which names are taken.
        written = _name_stamp(Path(tmp))
        # Windows: os.replace fails while the target is open in Excel etc.
        # Retry with a message instead of crashing mid-run.
        for attempt in range(tries):
            try:
                os.replace(tmp, path)
                _HELD.discard(_held_key(path))
                return written
            except PermissionError:
                if tries > 1:
                    if attempt == 0:
                        print(f"  ! {path.name} is open in another program, perhaps Excel. "
                              f"Close it. Trying again for up to a minute.")
                    time.sleep(_LOCKED_PAUSE_S)
        else:
            _HELD.add(_held_key(path))
            raise PermissionError(
                f"{path} stayed locked. Close the program using it and re-run; "
                f"the pending update was not lost (progress is tracked).")
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def free_to_write(path: Path, say=print) -> bool:
    """Whether atomic_write_text could replace *path* now, after waiting the
    same minute it waits while another program holds the file.

    For a command that writes a file only after doing something it cannot
    easily undo, as Rename writes the index after renaming the files, so it
    can stop before it starts rather than halfway.

    Windows will not replace a file that another program holds without
    letting others delete it, which is how Excel holds a CSV it has open.
    It refuses to rename such a file onto itself just the same, and that
    changes nothing a write would not, so that is what is tried here. The
    only change is to a name spelled in other letter case on disk, which
    takes the case given, as it does when the file is written. A program
    that holds a file and lets others delete it, as a virus scanner may for
    a moment, is not seen this way, and the write waits for it as it always
    has. A file not there yet is free, and so is any file on macOS and
    Linux, which replace a file whoever has it open."""
    path = Path(path)
    for attempt in range(_LOCKED_TRIES):
        try:
            os.replace(path, path)
            _HELD.discard(_held_key(path))
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            if attempt == 0:
                say(f"  ! {path.name} is open in another program, Excel perhaps. "
                    f"Close it, and this waits up to {_LOCKED_TRIES * _LOCKED_PAUSE_S} "
                    f"seconds for it.")
            time.sleep(_LOCKED_PAUSE_S)
        except OSError:
            return False
    _HELD.add(_held_key(path))
    return False


def atomic_write_json(path: Path, data, **how) -> Optional[tuple]:
    """`how` is passed on to atomic_write_text only when given, so a test's
    stand-in for it that takes no `tries` serves every other save as before.
    Half of a character is written as its escape (characters.json_escaped),
    so the file is always written and reads back as it was written."""
    return atomic_write_text(Path(path), json_text(data), **how)


def json_text(data, indent=2) -> str:
    """data as the JSON text atomic_write_json writes, which UTF-8 can always
    hold. For a JSON file written another way, Export history's say."""
    return json_escaped(json.dumps(data, indent=indent, ensure_ascii=False))


def backup_file(path: Path, backups_dir: Path) -> Optional[Path]:
    """Copy *path* into Backups with a timestamp. No-op if it doesn't exist."""
    path = Path(path)
    if not path.exists():
        return None
    backups_dir = Path(backups_dir)
    shared_folder.hold(backups_dir)
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = backups_dir / f"{path.stem}.{stamp}{path.suffix}.bak"
    server = shared_folder.on_server()
    # On the server a link left at the name counts as taken, so the copy is
    # never written through one, and the copy is made by a write that
    # refuses a link it finds there all the same.
    taken = os.path.lexists if server else os.path.exists
    n = 1
    while taken(dest):
        n += 1
        dest = backups_dir / f"{path.stem}.{stamp}-{n}{path.suffix}.bak"
    if server:
        # Read the way it is written, so a file swapped for a link while the
        # run goes on is never copied into the share from where it leads.
        with shared_folder.open_to_read(path, "rb") as src, \
                shared_folder.open_to_write(dest, "wb") as dst:
            shutil.copyfileobj(src, dst)
        shutil.copystat(path, dest, follow_symlinks=False)
        return dest
    shutil.copy2(path, dest)
    return dest


# ---------------------------------------------------------------------------
# CSV files (UTF-8 with BOM for Excel)
# ---------------------------------------------------------------------------

# What the rows a ledger could not take are kept under, beside it, the
# ledger's own name with this in place of ".csv". It is never a name the
# panel or a spreadsheet tool finds a ledger by, "* Index.csv" or
# "* Order History.csv", and never a CSV a person might open in Excel and so
# hold in turn.
WAITING_ENDING = " (rows waiting).json"

# Every ledger made in this run, by its file, so the run's way out can write
# in what is kept beside each one and say what still waits
# (rows_left_waiting). One run is one process outside the tests.
_LEDGERS = {}


# Windows says PermissionError for a file another program has open. A Mac,
# Linux and PaperPull Server say it only for a file or folder the run may not
# write, which no wait mends, and where the run had said the file was open in
# another program, perhaps Excel (a review of 2026-11-15).
_PERMISSION_IS_HELD = os.name == "nt"


def _refused_while_held(e: OSError) -> bool:
    """Whether a write was refused the way a file another program holds is
    refused. Windows says PermissionError while Excel has the file open, and
    a shared folder may say the file is busy while it is open on another
    computer. Only such a refusal is waited for."""
    import errno
    return ((isinstance(e, PermissionError) and _PERMISSION_IS_HELD)
            or e.errno in (errno.EBUSY, errno.ETXTBSY))


class _BrokeOff(OSError):
    """A ledger's write that failed after the file opened, a disk that filled
    or a shared folder that dropped, with where in the file it began. Rows
    before the break can be in the file, and the rows kept beside it carry
    that place, so none is written twice (_not_written)."""

    def __init__(self, began: Optional[int], error: OSError):
        super().__init__(error.errno, error.strerror or str(error))
        self.began, self.error = began, error


def _index_lines(lines):
    # Excel may save a Windows CSV, followed by PaperPull appends in UTF-8.
    # Latin-1 carries each byte through the text reader's newline handling.
    for i, line in enumerate(lines):
        raw = line.encode("latin-1")
        if i == 0:
            raw = raw.removeprefix(b"\xef\xbb\xbf")
        try:
            yield raw.decode("utf-8")
        except UnicodeDecodeError:
            yield raw.decode("cp1252", errors="replace")


class CsvFile:
    """An app's order history, receipt index or document index. They hold
    names other people chose and open in Excel on a double click, so every
    value goes in through sheets.store_value, which puts a quote in front
    of text a spreadsheet would take for a formula, and comes out through
    sheets.read_stored, which takes that quote off again. Whatever reads
    one of these files reads it here, or through read_stored_row as both
    spreadsheet tools do.

    Every app writes a saved document's row after it has recorded the
    document done for good, and an append to a file Excel had open used to
    give up at once with PermissionError. The app then recorded the saved
    document Failed, no later run asked for it again, and its row never
    reached the file, so Rename, Review Names, Verify and the move to a
    documents folder never reached the document. A receipt app appends its
    order history first, and a held order history cost the receipt index
    its row as well.

    Now a file another program holds is waited for once in a run, the
    minute atomic_write_text waits, and tried once with no wait after that.
    The rows it would not take are kept beside it, in the output folder and
    never in a documents folder, and go in, each once and in order, at the
    first chance the file is free, before any row after them. That is the
    next append, read_all or rewrite, and the run's way out
    (rows_left_waiting). So the next command of the app, whichever it is,
    finds them in the file. An append never raises into the download whose
    row it writes, unless the rows can be neither written nor kept."""

    def __init__(self, path: Path, columns: List[str], backups_dir: Optional[Path] = None,
                 once: bool = False):
        self.path = Path(path)
        self.columns = columns
        paths = _PATHS.get(_folder_key(self.path.parent))
        self._document_index = (paths is not None and self.path == getattr(
            paths, "document_index_csv", None) and "PDF Full Path" in columns)
        self._index_columns = ([*columns, DOCUMENT_KEY_COLUMN]
                               if self._document_index and DOCUMENT_KEY_COLUMN not in columns
                               else None)
        self._index_header = None
        self.backups_dir = backups_dir
        # A file that holds each row once. A document app's index gets a row
        # for each outcome, and an outcome that is tried again on the next
        # run, a capture that saved nothing, is written again on every run
        # it fails. Ally's index held seven rows, word for word alike, for one
        # tax form its page could not open (#152). A row of a saved file
        # carries the moment it was saved, so a second save is always a row
        # of its own. An order history holds one row per item bought, and two
        # alike items are two rows, so it never holds its rows once.
        self.once = once
        # The kept rows the last read_all gave back, by their marks. A
        # rewrite of what it read holds them as the command that read them
        # meant them, one it took out included, so they wait no longer once
        # the file is written (rewrite).
        self._read_waiting = set()
        _LEDGERS[_held_key(self.path)] = self

    @property
    def waiting_path(self) -> Path:
        """Where the rows this file could not take are kept, beside it."""
        return self.path.with_name(self.path.stem + WAITING_ENDING)

    def _stored(self, row: dict) -> dict:
        return {c: store_value(row.get(c, "")) for c in self._append_columns()}

    def _as_read(self, stored: dict) -> tuple:
        """A stored row as read_stored gives it back from the file, the way
        _held reads the rows already there."""
        return tuple(read_stored(stored.get(c, "")) or "" for c in
                     (self._index_columns or self.columns))

    def _ensure_header(self) -> None:
        if not self.path.exists() or self.path.stat().st_size == 0:
            columns = self._index_columns or self.columns
            with shared_folder.open_to_write(self.path, "w", encoding="utf-8-sig", newline="") as f:
                csv.DictWriter(f, fieldnames=columns, quoting=csv.QUOTE_MINIMAL).writeheader()
            self._index_header = columns

    def _append_columns(self) -> List[str]:
        """Keep the order and extra fields of an index that still has the
        app's columns. A new document index also gets a key column."""
        if "PDF Full Path" not in self.columns:
            return self.columns
        if self._index_header is None:
            try:
                with shared_folder.open_to_read(self.path, "r", encoding="latin-1", newline="") as f:
                    self._index_header = next(csv.reader(_index_lines(f)), None)
            except (OSError, csv.Error):
                pass
        if self._index_header is None:
            return self._index_columns or self.columns
        columns = self._path_columns(self._index_header)
        if all(c in columns for c in self.columns if c != DOCUMENT_KEY_COLUMN):
            return columns
        return self.columns

    def _path_columns(self, columns):
        """Append paths and reserve names in the same column even if the
        user moved it and changed its heading. Leave the header alone."""
        if "PDF Full Path" not in columns:
            expected = set(self.columns) - {DOCUMENT_KEY_COLUMN}
            header = set(columns) - {DOCUMENT_KEY_COLUMN}
            extra = header - expected
            if expected - header == {"PDF Full Path"} and len(extra) == 1:
                changed = extra.pop()
                if columns.count(changed) == 1:
                    return ["PDF Full Path" if c == changed else c for c in columns]
        return columns

    def _held(self) -> Optional[set]:
        """Every row the file holds, as read_stored gives it back, by this
        file's columns, or None when the file cannot be read as this app
        writes it. A file a person saved again from Excel in the code page
        of their Windows, with a name such as José in it, is not UTF-8, and
        a file with a field past the csv module's limit is not one it reads.
        Appending never read the file before, so such a file is appended to
        as it always was, rather than every row of a run failing to be
        written, with the files that run saved counted as failed."""
        if not self.path.exists():
            return set()
        columns = self._index_columns or self.columns
        try:
            with shared_folder.open_to_read(self.path, "r", encoding="utf-8-sig", newline="") as f:
                return {tuple(r.get(c) or "" for c in columns)
                        for r in (read_stored_row(row) for row in csv.DictReader(f))}
        except (OSError, UnicodeError, csv.Error):
            return None

    def append_rows(self, rows: Iterable[dict]) -> None:
        """Append rows, after any kept beside the file that it can take now.
        A file another program holds is waited for the first time in a run,
        and the rows it will not take are kept beside it, said, and written
        in later (the class's own words)."""
        rows = list(rows)
        paths = self._name_paths()
        if self._document_index and paths is not None:
            for i, row in enumerate(rows):
                raw = row.get("PDF Full Path")
                if raw and not row.get(DOCUMENT_KEY_COLUMN):
                    owner = paths._selected_names.get(_folder_key(raw))
                    if owner:
                        rows[i] = {**row, DOCUMENT_KEY_COLUMN: owner}
        kept = self._kept()
        entries = self._not_written(kept) if kept else []
        key = _held_key(self.path)
        first = key not in _HELD
        began = None
        try:
            self._write_in(entries, rows, _LOCKED_TRIES if first else 1)
            return
        except _BrokeOff as e:
            refused, began = e.error, e.began
        except OSError as e:
            refused = e
        _HELD.add(key)
        new = [self._stored(row) for row in rows]
        if self.once:
            # Kept as the file would hold them, each once.
            have = (self._held() or set()) | {self._as_read(e["row"]) for e in entries}
            fresh = []
            for stored in new:
                value = self._as_read(stored)
                if value not in have:
                    have.add(value)
                    fresh.append(stored)
            new = fresh
        if not new:
            return
        try:
            self._keep(entries + [{"id": os.urandom(8).hex(), "row": stored} for stored in new],
                       writing_from=began, unread=bool(kept and kept.get("unread")))
        except OSError:
            # Neither written nor kept, which only a folder that takes no
            # file at all does, and then nothing is saved anyway.
            raise refused
        self._said_kept(new, refused, first)

    def _name_paths(self):
        if "PDF Full Path" in self.columns:
            return _PATHS.get(_folder_key(self.path.parent))
        return None

    def _remember_append(self, before, file) -> None:
        # Only the tail needs reading if we opened the same version the
        # lookup read. It can include rows another writer appended too.
        paths = self._name_paths()
        if paths is None or paths._name_claims is None:
            return
        if paths._name_stamps.get(self.path) != _file_version(before):
            return
        file.flush()
        try:
            after = _file_version(os.fstat(file.fileno()))
            if after[1] <= before.st_size:
                return
            rows = self._read_rows([], offset=before.st_size)
        except (OSError, ValueError, csv.Error):
            return
        for row in rows:
            paths._name_claims.add_row(row)
        paths._name_stamps[self.path] = after

    def _open_to_append(self, tries: int):
        """The file opened to append to, tried `tries` times _LOCKED_PAUSE_S
        apart while another program holds it, as atomic_write_text tries,
        saying so once. OSError when it is not opened."""
        error = None
        for attempt in range(tries):
            try:
                return shared_folder.open_to_write(self.path, "a", encoding="utf-8-sig",
                                                   newline="")
            except OSError as e:
                if not _refused_while_held(e):
                    raise
                error = e
                if tries > 1:
                    if attempt == 0:
                        print(f"  ! {self.path.name} is open in another program, perhaps Excel. "
                              f"Close it. Trying again for up to a minute.", flush=True)
                    time.sleep(_LOCKED_PAUSE_S)
        raise error

    def _write_in(self, entries: list, rows: list, tries: int) -> None:
        """Append the kept rows still to go in, in order, each kept as
        store_value gave it, then `rows`. OSError when the file was not
        opened, and then nothing of it was written. _BrokeOff when the write
        failed after the file opened, with where it began."""
        self._index_header = None
        self._ensure_header()
        columns = self._append_columns()
        if self._document_index and self._index_header is None:
            raise OSError("Could not read the document index header.")
        held = self._held() if self.once else None
        cut = self._ends_mid_line()
        f = self._open_to_append(tries)
        began = None
        try:
            with f:
                if cut:
                    # A write cut short left its last row with no line break,
                    # and the next row went onto the same line, both lost (a
                    # review of 2026-11-15). That row is read as whole or not
                    # by _not_written either way.
                    f.write("\r\n")
                    f.flush()
                st = os.fstat(f.fileno())
                began = st.st_size
                if entries:
                    # Where they begin is kept with them until they are taken
                    # away below, so a run stopped in between, by Ctrl+C say,
                    # finds them in the file and writes none of them twice. An
                    # order history holds no row once, and would hold them twice.
                    try:
                        self._keep(entries, writing_from=began)
                    except OSError:
                        pass
                w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore",
                                   quoting=csv.QUOTE_MINIMAL)
                new = [{c: store_value(row.get(c, "")) for c in columns} for row in rows]
                for stored in [e["row"] for e in entries] + new:
                    if held is not None:
                        written = self._as_read(stored)
                        if written in held:
                            continue
                        held.add(written)
                    w.writerow(stored)
                self._remember_append(st, f)
        except OSError as e:
            # Rows before the break can be in the file. Taken as a refusal,
            # they were kept whole and written in again, so an order history,
            # which holds no row once, held them twice (a review of
            # 2026-11-15). The place the write began goes with them.
            raise _BrokeOff(began, e) from e
        _HELD.discard(_held_key(self.path))
        if entries:
            self._forget_kept()

    def _ends_mid_line(self) -> bool:
        """Whether the file's last row has no line break after it, as a write
        cut short leaves it. False for a file that cannot be read."""
        try:
            with shared_folder.open_to_read(self.path, "rb") as f:
                f.seek(0, os.SEEK_END)
                if f.tell() == 0:
                    return False
                f.seek(-1, os.SEEK_END)
                return f.read(1) not in (b"\n", b"\r")
        except OSError:
            return False

    def _write_waiting(self) -> list:
        """Write the rows kept beside the file into it, with one try and no
        wait, and give back the ones that still wait."""
        kept = self._kept()
        if not kept:
            return []
        entries = self._not_written(kept)
        if not entries:
            if not kept.get("unread"):
                self._forget_kept()
            return []
        try:
            self._write_in(entries, [], 1)
        except OSError:
            # A write that broke after some went in leaves the place it began
            # beside them, and only the rest still wait. All of them were
            # given back, and a rewrite of what read_all read wrote those
            # already in twice (a review of 2026-11-15).
            again = self._kept()
            if again and not again.get("unread"):
                return self._not_written(again)
            return entries
        return []

    def _kept(self) -> Optional[dict]:
        """What is kept beside the file, its rows in order, each with a mark
        of its own, and where in the file a write of them began, or None when
        nothing is kept. Read as a plain file of its own, so on PaperPull
        Server a link left at the name is never read through. A file there
        that cannot be read as one holds no rows here and is left as it is
        ("unread")."""
        unread = {"rows": [], "from": None, "unread": True}
        try:
            # Made whole as read, since its rows hold a provider's text and
            # are written into the ledger as they come back.
            data = whole_json(json.loads(shared_folder.read_text(self.waiting_path)))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            return unread
        rows = data.get("rows") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            return unread
        entries = []
        for entry in rows:
            row = entry.get("row") if isinstance(entry, dict) else None
            if isinstance(row, dict) and isinstance(entry.get("id"), str):
                entries.append({"id": entry["id"], "row": {
                    str(k): v if isinstance(v, str) else "" for k, v in row.items()}})
        at = data.get("writing_from")
        return {"rows": entries, "from": at if type(at) is int and at >= 0 else None}

    def _keep(self, entries: list, writing_from: Optional[int] = None,
              unread: bool = False) -> None:
        """Write what is kept beside the file, whole or not at all, tried once.
        A link left at the name is replaced and never written through
        (atomic_write_text). A file there that could not be read is copied
        into Backups first, when it is a plain file of its own."""
        path = self.waiting_path
        if unread and self.backups_dir is not None and not shared_folder.linked(path):
            try:
                backup_file(path, self.backups_dir)
            except OSError:
                pass
        data = {"note": "Rows PaperPull could not write into %s, most often because another "
                        "program had it open. They go into it by themselves the next time the "
                        "app can write it. Leave this file where it is." % self.path.name,
                "ledger": self.path.name, "rows": entries}
        if writing_from is not None:
            data["writing_from"] = writing_from
        atomic_write_text(path, json_text(data) + "\n", tries=1)

    def _forget_kept(self) -> None:
        """Take away what was kept beside the file, once its rows are in. A
        file that will not go keeps the place its rows were written from, so
        a later look finds them in the file and writes none again."""
        try:
            os.unlink(self.waiting_path)
        except OSError:
            pass

    def _not_written(self, kept: dict) -> list:
        """The kept rows the file does not hold yet. A write of them stopped
        after it wrote them and before it took them away left the place it
        began at, and the rows found there, in order, are in already."""
        entries, at = kept["rows"], kept["from"]
        if not entries or at is None:
            return entries
        import io
        columns = self._append_columns()
        done = 0
        try:
            with shared_folder.open_to_read(self.path, "rb") as f:
                f.seek(at)
                tail = f.read()
            # A write cut short can end in half a character, and a strict
            # read of it took every row before for one not yet written.
            for line, entry in zip(csv.reader(io.StringIO(tail.decode("utf-8", "replace"),
                                                          newline="")), entries):
                if [read_stored(v) for v in line] != [read_stored(entry["row"].get(c, ""))
                                                      for c in columns]:
                    break
                done += 1
        except (OSError, UnicodeError, csv.Error):
            return entries
        return entries[done:]

    def _said_kept(self, rows: list, error: OSError, first: bool) -> None:
        """What a run says when rows are kept, in full the first time in a
        run, and in a line of its own for each document after that."""
        name, one = self.path.name, len(rows) == 1
        saved = " What was downloaded is saved." if any(
            r.get("PDF Full Path") or r.get("PDF Filename") for r in rows) else ""
        if not first:
            print("  %s kept beside %s as well, since it is still not free.%s"
                  % ("Its row is" if one else "Its %d rows are" % len(rows), name, saved),
                  flush=True)
            return
        held = _refused_while_held(error)
        why = ("was still held by another program after a minute" if held
               else "could not be written (%s)" % type(error).__name__)
        print("  ! %s %s, so %s kept beside it, in %s.%s %s into %s %s."
              % (name, why, "the new row is" if one else "the %d new rows are" % len(rows),
                 self.waiting_path.name, saved, "The row goes" if one else "They go", name,
                 "once that file is closed" if held else "once it can be written"),
              flush=True)

    def read_all(self) -> List[dict]:
        """Every row of the file, then the rows kept beside it that it has not
        taken yet, as it will hold them. Those are written in first when the
        file is free, with one try and no wait, so a command that reads the
        ledger finds them in it."""
        waiting = self._write_waiting()
        self._read_waiting = {e["id"] for e in waiting}
        return self._read_rows(waiting)

    def _rows_for_names(self) -> List[dict]:
        """Read the ledger and its pending rows without writing either."""
        kept = self._kept()
        return self._read_rows(self._not_written(kept) if kept else [], for_names=True)

    def _read_rows(self, waiting, *, offset=0, for_names=False) -> List[dict]:
        rows = []
        if self.path.exists():
            index = "PDF Full Path" in self.columns
            encoding = "latin-1" if index else "utf-8-sig"
            with shared_folder.open_to_read(self.path, "r", encoding=encoding, newline="") as f:
                reader = csv.DictReader(_index_lines(f) if index else f)
                columns = reader.fieldnames
                if index:
                    self._index_header = columns
                if offset:
                    # The appended rows use the writer's columns even when
                    # the existing index header no longer matches them.
                    reader.fieldnames = self._append_columns()
                    f.seek(offset)
                elif for_names and index and columns:
                    reader.fieldnames = self._path_columns(columns)
                rows = [read_stored_row(r) for r in reader]
        return rows + [{c: read_stored(e["row"].get(c, "")) for c in self._append_columns()}
                       for e in waiting]

    def rewrite(self, rows: List[dict], backup: bool = True) -> None:
        """Backup then atomically rewrite the whole file. A command that
        writes the same file again and again backs it up the first time.

        The kept rows the last read_all gave back are in `rows` as the
        command that read them meant them, so once the file is written they
        wait no longer, and Meijer's taking out the rows of a purchase no
        longer listed takes out those kept as well. Any kept since go in
        after."""
        if backup and self.backups_dir is not None:
            backup_file(self.path, self.backups_dir)
        # The kept rows the file held already, from the place a write of them
        # began, read before the file is written over. A command read them
        # in the file and meant them in `rows`, and they went in a second
        # time after (a review of 2026-11-15).
        kept = self._kept()
        already = set()
        if kept and kept["rows"] and kept["from"] is not None:
            still = {e["id"] for e in self._not_written(kept)}
            already = {e["id"] for e in kept["rows"] if e["id"] not in still}
        self._replace_rows(rows)
        paths = self._name_paths()
        if paths is not None:
            paths._name_claims = None
        read, self._read_waiting = self._read_waiting, set()
        if not kept or not kept["rows"]:
            return
        left = [e for e in kept["rows"] if e["id"] not in read and e["id"] not in already]
        try:
            if not left:
                self._forget_kept()
                return
            if len(left) < len(kept["rows"]) or kept["from"] is not None:
                # The place a stopped write began is no place in the file
                # written now.
                self._keep(left)
        except OSError:
            return
        self._write_waiting()

    def _replace_rows(self, rows: List[dict]) -> None:
        columns = self._index_columns or self.columns
        if self._document_index and self.path.exists():
            self._append_columns()
            columns = self._index_header or columns
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=columns, quoting=csv.QUOTE_MINIMAL)
        w.writeheader()
        for row in rows:
            w.writerow({c: store_value(row.get(c, "")) for c in columns})
        atomic_write_text(self.path, "\ufeff" + buf.getvalue())
        self._index_header = columns


def rows_left_waiting() -> list:
    """For a run's way out. Each ledger made in this run that has rows kept
    beside it tries once more, with no wait, to take them, and each that
    still has some is given as (its name, how many, where they are kept)."""
    left = []
    for ledger in list(_LEDGERS.values()):
        waiting = ledger._write_waiting()
        if waiting:
            left.append((ledger.path.name, len(waiting), ledger.waiting_path.name))
    return left


# ---------------------------------------------------------------------------
# Progress / discovery stores
# ---------------------------------------------------------------------------

def _whole_key(key):
    return whole_characters(key) if isinstance(key, str) else key


def _whole_records(raw: dict) -> dict:
    """A store's records as its file holds them, with their text whole. Two
    keys that come out the same, one written with a half and one with
    U+FFFD in its place, say, are one record then, which keeps the fields
    of both, a later key's over an earlier one's, so nothing either held is
    lost."""
    made = whole_json(raw)
    if made is raw or len(made) == len(raw):
        return made
    out = {}
    for key, rec in raw.items():
        key, rec = _whole_key(key), whole_json(rec)
        if isinstance(out.get(key), dict) and isinstance(rec, dict):
            out[key] = {**out[key], **rec}
        else:
            out[key] = rec
    return out


def _read_records(path):
    with shared_folder.open_to_read(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return _whole_records(raw) if isinstance(raw, dict) else None


class JsonStore:
    """A dict-of-records JSON file with atomic writes, backups, and
    corrupt-file recovery.

    It holds text whole, as the CSV files beside it do (characters.py). Half
    of a character in a record or a key is U+FFFD here, read or written, and
    a record is asked for by its key made whole the same way, so a key
    holding a half finds its record, and a CSV row naming it finds the same
    one. Up to now a half stopped the save with UnicodeEncodeError, and
    nothing was written down. Kept exactly instead, as its escape, the
    record and the row beside it disagreed, and Rename, which finds a
    receipt's record by the order number its row holds, left every such
    file as it was.

    So two keys that differ only by a half, or by a half and U+FFFD, are
    one record, as they are one row in a CSV. A name a disk gave Python,
    which Linux gives with a half for each byte it cannot read as UTF-8,
    is kept with U+FFFD there too and names no file, where the save used to
    stop. PaperPull makes no such name, since every name it makes is made
    whole (sanitize_component)."""

    def __init__(self, path: Path, backups_dir: Optional[Path] = None):
        self.path = Path(path)
        paths = _PATHS.get(_folder_key(self.path.parent))
        if paths is not None and self.path == paths.progress_json:
            paths._progress = self
            paths._name_claims = None
        self.backups_dir = backups_dir
        self.data: Dict[str, dict] = {}
        self._loaded = False
        self._name_stamp = None
        # The records as the file holds them, read or last written, or None
        # when that is not known. The save on the way out writes nothing
        # when the records are still these.
        self._as_written: Optional[str] = None
        # The account names the records held when a listing began (#201,
        # #280), or None outside a listing.
        self._names_before: Optional[set] = None

    def start_listing(self) -> None:
        """Note the account names the records hold as a listing begins, the
        records read first when they have not been (#201, #280)."""
        if not self._loaded:
            self.load()
        self._names_before = account_names(self.data.values())

    def finish_listing(self) -> Optional[Tuple[set, set]]:
        """The account names the records held when the listing began and
        the ones they hold now, or None when no listing began, and the note
        is dropped. listing.read_whole compares them with the names known
        at the end of the last listing read whole (#280 review)."""
        before, self._names_before = self._names_before, None
        if before is None:
            return None
        return before, account_names(self.data.values())

    def _canonical(self) -> str:
        return json.dumps(self.data, sort_keys=True, ensure_ascii=False, default=str)

    def _name_paths(self):
        paths = _PATHS.get(_folder_key(self.path.parent))
        return paths if paths is not None and paths._progress is self else None

    def refresh_for_rename(self):
        # Rename writes the progress records back after moving the files.
        if (self._name_paths() is not None
                and _name_stamp(self.path, unknown=self._name_stamp) != self._name_stamp):
            self.load()

    def load(self) -> Dict[str, dict]:
        paths = self._name_paths()
        if paths is not None:
            stamp = _name_stamp(self.path, unknown=_UNKNOWN_STAMP)
            if stamp is _UNKNOWN_STAMP and self._loaded:
                return self.data
            exists = stamp is not None
        else:
            exists = self.path.exists()
        if exists:
            broken = False
            try:
                records = _read_records(self.path)
                if records is not None:
                    self.data = records
                    self._as_written = self._canonical()
                else:
                    # Valid JSON of the wrong shape, a list or a bare null.
                    # This used to fall through and leave data empty, so the
                    # next save replaced the file with {} and the record of
                    # everything ever downloaded went with it. It is as
                    # unusable as a truncated file, so it is treated as one.
                    broken = True
            except (json.JSONDecodeError, OSError):
                broken = True
            if broken:
                # Corrupt file: preserve it for inspection, start fresh,
                # try latest backup.
                if self.backups_dir is not None:
                    backup_file(self.path, self.backups_dir)
                recovered = self._recover_from_backup()
                self.data = recovered if recovered is not None else {}
        elif paths is not None and self._name_stamp is not None:
            # A file removed since the last load no longer owns any names.
            self.data = {}
            self._as_written = self._canonical()
        self._loaded = True
        if paths is not None:
            self._name_stamp = stamp
            paths._name_claims = None
        return self.data

    def _recover_from_backup(self) -> Optional[Dict[str, dict]]:
        if self.backups_dir is None or not Path(self.backups_dir).exists():
            return None
        candidates = Path(self.backups_dir).glob(f"{self.path.stem}.*.bak")
        if shared_folder.on_server():
            # A backup left as a link is never read on the server, since
            # what it leads to would be saved into the share as the records.
            candidates = [c for c in candidates if not shared_folder.linked(c)]
        candidates = sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True)
        for c in candidates:
            try:
                # A plain file of its own, never a pipe, and on the server
                # never through a link left after the look above, which
                # would put what it leads to into the share as the records.
                raw = json.loads(shared_folder.read_text(c))
                if isinstance(raw, dict):
                    return _whole_records(raw)
            except (ValueError, OSError):
                continue
        return None

    def save(self, backup: bool = False, leaving: bool = False) -> None:
        """Write the records to the file.

        `leaving` is for the save every app makes on its way out, in the
        finally of its main. When another program holds the file, that save
        says in one line that the file was not written and where, and the
        run ends as it would have. It used to raise out of the finally after
        its minute, so the person saw a traceback in place of how the run
        ended, and the panel never got the run's result, which is written
        after it. A file this run already waited for and could not write, as
        when Rename's check finds progress.json held and stops, is tried once
        more and not waited for again."""
        # Some callers change the records directly before asking for a save.
        paths = self._name_paths()
        if paths is not None:
            paths._name_claims = None
        if backup and self.backups_dir is not None:
            backup_file(self.path, self.backups_dir)
        if not leaving:
            self._name_stamp = atomic_write_json(self.path, self.data)
            self._as_written = self._canonical()
            return
        # A run that changed nothing, a preview or a Verify, has nothing to
        # write, and a held file then costs it nothing and is not reported.
        now = self._canonical()
        if now == self._as_written:
            return
        try:
            if _held_key(self.path) in _HELD:
                self._name_stamp = atomic_write_json(self.path, self.data, tries=1)
            else:
                self._name_stamp = atomic_write_json(self.path, self.data)
            self._as_written = now
        except PermissionError:
            _UNSAVED.append(str(self.path))
            print("  ! %s in this app's output folder could not be written, so it keeps "
                  "what was last saved in it. Close any program that has it open before "
                  "the next run." % self.path.name, flush=True)

    def get(self, key: str) -> Optional[dict]:
        if not self._loaded:
            self.load()
        made = _whole_key(key)
        found = self.data.get(made)
        if found is None and made is not key:
            # Put into data straight under the key as given, not by update.
            found = self.data.get(key)
        return found

    def update(self, key: str, record: dict, save: bool = True) -> None:
        if not self._loaded:
            self.load()
        made = _whole_key(key)
        existing = self.data.get(made, {})
        if made is not key and key in self.data:
            # A record put into data straight under the key as given, not
            # by update, joins the one held under the key made whole, which
            # keeps its own fields over it, so neither is left to be lost
            # when the file is read whole again.
            put = whole_json(self.data.pop(key))
            if isinstance(put, dict) and isinstance(existing, dict):
                existing = {**put, **existing}
        key = made
        existing.update(whole_json(record))
        existing["updated_at"] = datetime.now().isoformat(timespec="seconds")
        self.data[key] = existing
        paths = self._name_paths()
        claims = paths._name_claims if paths is not None else None
        if save:
            if claims is not None and paths._name_stamps.get(self.path) != self._name_stamp:
                claims = None
            self.save()
        if claims is not None:
            # Only this record changed, so the rest of the cache still holds.
            claims.set_record(key, existing)
            paths._name_claims = claims
            if save:
                paths._name_stamps[self.path] = self._name_stamp


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")
