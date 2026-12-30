"""File names from a pattern of named fields (#50).

    {date:yyyymmdd}[ - {provider}][ -- {number|kind}]

A pattern is text with fields in it. What it can say is deliberately
small, because the people writing one are not programmers and a pattern
must never be able to run anything.

    {field}             the field's value
    {date:yyyy-mm-dd}   a date written that way. The pieces are yyyy, yy,
                        mm, m, dd, d, mmm (Jan) and mmmm (January), and
                        anything else in the format is written as it is
    {a|b|c}             the first of these fields that has a value
    [ ... ]             an optional section. If any field inside it is
                        empty the whole section is left out, separators
                        and all, which is what stops a provider with no
                        order number leaving "Amazon -- " with nothing after
    \\[ \\] \\{ \\}           a bracket or a brace written as itself
    /                   a folder, as in {provider}/{year}/{date} {summary}

Everything else is written as it stands. The caller makes the result safe
for the file system, so this only ever assembles text.

A / in the pattern's own text puts files in folders, inside the folder a
document is filed in today, Statements or Receipts or the like (#101).
Only a / the pattern writes makes a folder. One in a field's value, an
account written "Joint/Savings", stays in the value and is made safe with
it, as it always was, so nothing a provider writes can make a folder. A
folder whose fields are all empty is left out, so
{provider}/[{account}/]{date} files a document with no account one
folder up. A pattern may go three folders deep, every folder has to name a
field, and the name after the last / has to name one too (check).

The fields are the ones docs/file-naming.md settled on from an audit of
every app, and a pattern naming anything else is refused with a message
saying which field and where, so a typo is caught when the pattern is set
and not discovered as a folder of oddly named files.

A pattern that starts with {{ or {% is refused for now. Those are kept
free for a Jinja mode, if one is ever needed, so a pattern written today
can never mean something different tomorrow.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Union

# Every field a pattern may name. year and month come from date.
FIELDS = ("date", "year", "month", "provider", "owner", "kind", "summary",
          "number", "account", "total", "store", "type", "part")

DATE_FIELDS = ("date",)

MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")

# The patterns that reproduce every name as it was before patterns
# existed, to the character, and a test renders each app's names both
# ways. They are the same for both kinds. Statements carried the kind the
# call passed too, which is usually nothing and sometimes Tax Document,
# and a statements default without it renamed those.
DEFAULT_RECEIPTS = "{date:yyyy-mm-dd}[ {owner}] {provider} {summary}[ {kind}][ ({part})]"
DEFAULT_STATEMENTS = DEFAULT_RECEIPTS

_DATE_TOKEN = re.compile(r"yyyy|yy|mmmm|mmm|mm|m|dd|d")
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")

# The most folders a pattern may make, one inside another.
MOST_FOLDERS = 3
# The deepest optional section nesting [...] a pattern may use, so deeply
# nested brackets never hit Python's recursion limit.
MOST_NESTING = 16

# What a / of the pattern's own text is written as while a pattern renders
# into folders (render_path), so it is told from a / in a field's value. A
# value never carries it, since it is taken out of every value first, and a
# file name could never hold it, as storage makes every name safe.
_FOLDER = "\x00"

# The name {account} renders for each account, from account_aliases in an
# app's config (#281), keyed by the account's name as the account map
# compares it (storage.account_name). load_config sets it for a run, and
# fields_of reads it, so a download and Rename name a file alike. Only the
# name changes. A record keeps the account as the site lists it, its key
# among them, so an alias added later never has a document downloaded
# again, and Rename moves each file to its new name.
ALIASES_KEY = "account_aliases"
_ACCOUNT_ALIASES: dict = {}
# The name {kind} renders for each kind, from kind_aliases in an app's
# config (#300), keyed by the kind as {kind} renders it without the map,
# Statement or Tax Document say, compared without case. load_config sets it
# for a run. Only the name changes, as with account_aliases: a record keeps
# its category, so the folder a document is filed in, its key and what
# stops a second download stay as they were, and Rename moves each file
# to its new name.
KIND_ALIASES_KEY = "kind_aliases"
# The same map set once for every provider. The control panel writes it into
# every account's config, as it writes a shared filename pattern, and an
# account's own kind_aliases wins over it whole (kind_aliases_of).
SHARED_KIND_ALIASES_KEY = "shared_kind_aliases"
KIND_FILENAME_PATTERNS_KEY = "kind_filename_patterns"

# The "(1 of 3)" that marks one file of several for a document. Rename reads
# it back from a file name (renaming._part_of), so a name of the person's own
# may not hold it (read_kind_aliases), or Rename would take the name for a
# part and add another.
PART_MARKER = re.compile(r"\((\d+) of (\d+)\)", re.IGNORECASE)
_KIND_ALIASES: dict = {}
_KIND_FILENAME_PATTERNS: dict = {}
KIND_NAMES_CLASH = "files of the two kinds could not be told apart"
# Every name Windows keeps for a device, which an alias may not be, with or
# without an ending (read_account_aliases).
_DEVICE_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
    + ["%s%s" % (port, n) for port in ("COM", "LPT")
       for n in list("0123456789") + ["¹", "²", "³"]])


class PatternError(ValueError):
    """A pattern that cannot be used, with where and why."""

    def __init__(self, message: str, position: int):
        super().__init__("%s (at character %d)" % (message, position + 1))
        self.position = position
        self.reason = message


@dataclass
class _Text:
    text: str


@dataclass
class _Field:
    names: List[str]
    fmt: str = ""


@dataclass
class _Optional:
    parts: list = field(default_factory=list)


_Node = Union[_Text, _Field, _Optional]


def parse(pattern: str) -> List[_Node]:
    """The pattern as parts, or a PatternError saying what is wrong."""
    if not isinstance(pattern, str) or not pattern.strip():
        raise PatternError("the pattern is empty", 0)
    if pattern.lstrip().startswith(("{{", "{%")):
        raise PatternError("a pattern starting {{ or {% is kept for a later "
                           "template mode and is not understood yet", 0)
    stack: List[list] = [[]]
    opened: List[int] = []
    text = []
    i = 0

    def flush():
        if text:
            stack[-1].append(_Text("".join(text)))
            text.clear()

    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\" and i + 1 < len(pattern) and pattern[i + 1] in "[]{}\\":
            text.append(pattern[i + 1])
            i += 2
            continue
        if ch == "{":
            end = pattern.find("}", i)
            if end < 0:
                raise PatternError("a { is never closed", i)
            flush()
            stack[-1].append(_field(pattern[i + 1:end], i))
            i = end + 1
            continue
        if ch == "}":
            raise PatternError("a } with no { before it", i)
        if ch == "[":
            if len(opened) >= MOST_NESTING:
                raise PatternError("optional sections are nested too deeply", i)
            flush()
            node = _Optional()
            stack[-1].append(node)
            stack.append(node.parts)
            opened.append(i)
            i += 1
            continue
        if ch == "]":
            if len(stack) == 1:
                raise PatternError("a ] with no [ before it", i)
            flush()
            stack.pop()
            opened.pop()
            i += 1
            continue
        text.append(ch)
        i += 1
    if opened:
        raise PatternError("a [ is never closed", opened[-1])
    flush()
    parts = stack[0]
    if not any(isinstance(n, (_Field, _Optional)) for n in parts):
        raise PatternError("the pattern names no field, so every file would "
                           "get the same name", 0)
    return parts


def _field(body: str, position: int) -> _Field:
    head, _, fmt = body.partition(":")
    names = [n.strip() for n in head.split("|")]
    if not all(names):
        raise PatternError("a field with no name", position)
    for name in names:
        if name not in FIELDS:
            raise PatternError('there is no field called "%s". The fields '
                               'are %s' % (name, ", ".join(FIELDS)), position)
    if fmt:
        if any(n not in DATE_FIELDS for n in names):
            raise PatternError("only a date can have a format, as in "
                               "{date:yyyy-mm-dd}", position)
        if not _DATE_TOKEN.search(fmt):
            raise PatternError('the date format "%s" has none of yyyy, yy, '
                               'mm, m, dd, d, mmm or mmmm in it' % fmt, position)
    return _Field(names, fmt)


def format_date(value: str, fmt: str) -> str:
    """An ISO date written in `fmt`. A value that is not a date is written
    as it is, since a record from before dates were checked may hold one,
    and a name with its old text in it beats a run that stops."""
    m = _ISO.match(value or "")
    if not m or not fmt:
        return value or ""
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= mo <= 12):
        return value
    table = {"yyyy": "%04d" % y, "yy": "%02d" % (y % 100),
             "mmmm": MONTHS[mo - 1], "mmm": MONTHS[mo - 1][:3],
             "mm": "%02d" % mo, "m": str(mo), "dd": "%02d" % d, "d": str(d)}
    return _DATE_TOKEN.sub(lambda t: table[t.group(0)], fmt)


def _value(node: _Field, fields: dict, slash: str = "/") -> str:
    for name in node.names:
        raw = fields.get(name)
        text = "" if raw is None else str(raw).strip()
        if slash != "/":
            # Rendering into folders, where only the pattern's own / may
            # stand for one. The mark it is written as is taken out of a
            # value, which a file name could never have held anyway.
            text = text.replace(slash, "").strip()
        if text:
            return format_date(text, node.fmt) if node.fmt else text
    return ""


def _render(parts: list, fields: dict, slash: str = "/") -> Optional[str]:
    """The parts as text, or None when a field directly in them is empty,
    which is what makes an optional section drop out. A / of the pattern's
    own text is written as `slash`."""
    out = []
    for node in parts:
        if isinstance(node, _Text):
            out.append(node.text.replace("/", slash))
        elif isinstance(node, _Field):
            v = _value(node, fields, slash)
            if not v:
                return None
            out.append(v)
        else:
            inner = _render(node.parts, fields, slash)
            out.append(inner or "")
    return "".join(out)


def _render_all(parts: list, fields: dict, slash: str) -> str:
    """The whole pattern, where a field outside any optional section that
    is empty is left empty rather than dropping anything."""
    out = []
    for node in parts:
        if isinstance(node, _Text):
            out.append(node.text.replace("/", slash))
        elif isinstance(node, _Field):
            out.append(_value(node, fields, slash))
        else:
            out.append(_render(node.parts, fields, slash) or "")
    return "".join(out)


def render(pattern: str, fields: dict) -> str:
    """The pattern filled in from `fields`. A field that is empty outside
    any optional section is left empty, so the words around it stay, and
    the caller's cleanup closes the gap."""
    return _render_all(parse(pattern), fields, "/")


def render_path(pattern: str, fields: dict) -> List[str]:
    """The pattern filled in from `fields` as the folders it names and then
    the file's name, each as text the caller still has to make safe. A
    pattern with no / gives the name alone, exactly as render writes it.

    Only a / of the pattern's own text divides them. A / in a value stays
    in that folder's or that name's text, where making it safe takes it
    out, as it always did. A folder whose text is empty is given here as
    empty, and the caller leaves it out."""
    parts = parse(pattern)
    if "/" not in _flat(parts):
        return [_render_all(parts, fields, "/")]
    return _render_all(parts, fields, _FOLDER).split(_FOLDER)


def check(pattern: str, *, allow_fixed_folders: bool = False,
          strict_folders: bool = False) -> Optional[str]:
    """Why a pattern cannot be used, or None. For the settings page."""
    try:
        nodes = parse(pattern)
    except PatternError as e:
        return str(e)
    return _folders_problem(nodes, allow_fixed_folders=allow_fixed_folders,
                            strict_folders=strict_folders)


# What stands in the pattern for a field, and for each bracket of an
# optional section, while _folders_problem reads its folders.
_A_FIELD, _OPENS, _CLOSES = object(), object(), object()


def _flat(nodes):
    """The pattern as one run of its own characters, a mark for each field
    and for each bracket of an optional section, in and out of optional
    parts."""
    for node in nodes:
        if isinstance(node, _Text):
            yield from node.text
        elif isinstance(node, _Field):
            yield _A_FIELD
        else:
            yield _OPENS
            yield from _flat(node.parts)
            yield _CLOSES


def _folders_problem(nodes, *, allow_fixed_folders: bool = False,
                     strict_folders: bool = False) -> Optional[str]:
    """What is wrong with the folders a pattern makes, or None.

    Every folder has to name a field unless `allow_fixed_folders` is true
    (for per-kind patterns such as kind_filename_patterns, which may name a
    fixed folder like "Tax Documents" when kind_folders is false). When
    `strict_folders` is true (used for kind_filename_patterns), fixed folder
    text—including text left behind when optional or empty fields drop out—
    is held to the same safety rules as an alias (_alias_problem), and a
    folder whose only fields are optional counts as fixed when
    `allow_fixed_folders` is false. Plain patterns keep `strict_folders=False`
    so existing configs behave identically. The name after the last / always
    has to name a field, or every file in a folder would take that one name.
    A / that starts the pattern, or two with nothing between them, would make
    a folder with no name at all, and one that ends it a file with none."""
    pieces = [[]]
    for item in _flat(nodes):
        if item == "/":
            pieces.append([])
        else:
            pieces[-1].append(item)
    if len(pieces) == 1:
        return None
    if len(pieces) - 1 > MOST_FOLDERS:
        return ("a pattern can put files at most %d folders deep, and this one has %d "
                "folders, one for each /" % (MOST_FOLDERS, len(pieces) - 1))
    for i, piece in enumerate(pieces):
        if i == len(pieces) - 1:
            if _A_FIELD in piece:
                continue
            words = "".join(c for c in piece if isinstance(c, str)).strip()
            if not words:
                return ("a / at the end of the pattern would leave files with no name, so "
                        "end it with the file's own name, as in {provider}/{date} {summary}")
            return ('the name after the last /, "%s", names no field, so every file in a '
                    "folder would get that one name" % words)
        if not strict_folders and not allow_fixed_folders:
            if _A_FIELD in piece:
                continue
            words = "".join(c for c in piece if isinstance(c, str)).strip()
            if not words:
                if i == 0:
                    return ("a / at the start of the pattern would make a folder with no name, "
                            "so start with a field, as in {provider}/{date} {summary}")
                return "two / with nothing between them would make a folder with no name"
            return ('the folder "%s" names no field. Every folder has to name one, as '
                    "{provider} or {year} does, since files are already filed in a folder "
                    "of their kind" % words)
        # Strict folder checks (used only for kind_filename_patterns):
        # 1. Refuse any optional section with no field inside it (which would
        #    render unconditionally), any optional section whose literal text
        #    alone collapses to a Windows device name (e.g. "[LPT¹.{year}]"),
        #    and any invisible/control char in folder text. Never echo the
        #    folder's text in messages, as it may contain private words.
        import unicodedata
        from .run_reporting import on_one_line
        opt_stack: List[list] = []  # each entry: [has_field, [chars...]]
        all_chars = []
        depth = 0
        required_text = []
        has_required_field = False
        for item in piece:
            if item is _OPENS:
                opt_stack.append([False, []])
                depth += 1
            elif item is _CLOSES:
                if opt_stack:
                    had_field, opt_chars = opt_stack.pop()
                    if not had_field:
                        return "a folder has an optional section with no field in it"
                    opt_words = "".join(opt_chars).strip()
                    if (opt_words
                            and opt_words.strip(" .").split(".")[0].strip().upper()
                            in _DEVICE_NAMES):
                        return "a folder cannot be used: its name is a Windows device name"
                depth = max(0, depth - 1)
            elif item is _A_FIELD:
                for entry in opt_stack:
                    entry[0] = True
                if depth == 0:
                    has_required_field = True
            elif isinstance(item, str):
                all_chars.append(item)
                for entry in opt_stack:
                    entry[1].append(item)
                if depth == 0:
                    required_text.append(item)
        all_text = "".join(all_chars)
        if not on_one_line(all_text):
            return "a folder holds a line break or another control character"
        if any(unicodedata.category(c) == "Cf" for c in all_text):
            return "a folder holds an invisible character that changes how text is shown"
        required_words = "".join(required_text).strip()
        if _A_FIELD in piece:
            if required_words:
                if not has_required_field:
                    if not allow_fixed_folders:
                        return ("a folder names no required field. Every folder has "
                                "to name one, as {provider} or {year} does, since files are "
                                "already filed in a folder of their kind")
                    problem = _fixed_folder_problem(required_words)
                    if problem:
                        return problem
                else:
                    # Even with a required field, empty field values leave
                    # `required_words`, which must not collapse to a Windows
                    # device name (before or after _folder_name strips dots)
                    # or hold invisible formatting marks.
                    if required_words.strip(" .").split(".")[0].strip().upper() in _DEVICE_NAMES:
                        return "a folder cannot be used: its name is a Windows device name"
                    from .storage import _folder_name
                    cleaned = _folder_name(required_words)
                    if cleaned:
                        problem = _alias_problem(cleaned)
                        if problem:
                            return "a folder cannot be used: %s" % problem
            continue
        words = "".join(c for c in piece if isinstance(c, str)).strip()
        if not words:
            if i == 0:
                return ("a / at the start of the pattern would make a folder with no name, "
                        "so start with a field, as in {provider}/{date} {summary}")
            return "two / with nothing between them would make a folder with no name"
        if allow_fixed_folders:
            if _OPENS in piece or _CLOSES in piece:
                return "a folder has an optional section with no field in it"
            problem = _fixed_folder_problem(words)
            if problem:
                return problem
            continue
        return ("a folder names no field. Every folder has to name one, as "
                "{provider} or {year} does, since files are already filed in a folder "
                "of their kind")
    return None


def _fixed_folder_problem(words: str) -> Optional[str]:
    """Why `words`, a folder name with no required field, cannot be used, or None.
    Never echoes `words`, since a user-chosen folder name may hold private text."""
    import unicodedata
    from .run_reporting import on_one_line
    from .storage import _folder_name
    if not on_one_line(words):
        return "a folder holds a line break or another control character"
    normalized = unicodedata.normalize("NFC", words)
    problem = _alias_problem(normalized)
    if problem:
        return "a folder cannot be used: %s" % problem
    cleaned = _folder_name(normalized)
    if cleaned and cleaned != normalized:
        problem = _alias_problem(cleaned)
        if problem:
            return "a folder cannot be used: %s" % problem
    return None


def set_account_aliases(aliases) -> None:
    """The aliases {account} renders for this run, as read_account_aliases
    took them, {} for none. load_config sets them for every config it
    reads, so no alias of one config outlives it."""
    global _ACCOUNT_ALIASES
    _ACCOUNT_ALIASES = dict(aliases or {})


def account_aliases() -> dict:
    """The aliases this run names files with (set_account_aliases)."""
    return dict(_ACCOUNT_ALIASES)


def alias_of(account: str, aliases: Optional[dict] = None) -> str:
    """The name {account} renders for `account`, its alias when the map
    names it, compared as the account map compares names, else the
    account as it is. `aliases` left out is this run's map."""
    mapped = _ACCOUNT_ALIASES if aliases is None else aliases
    if not account or not mapped:
        return account
    from .storage import account_name
    return mapped.get(account_name(account), account)


def read_account_aliases(raw) -> tuple:
    """account_aliases as a config holds them, read for naming (#281).

    Returns (aliases, entry, why). `aliases` maps each account, its name as
    the account map compares it (storage.account_name), to the name
    {account} renders, and is {} for none and for a map that cannot be
    used. When it cannot, `entry` is the place in the map of the first
    entry that keeps it from being used, 0 for the map as a whole, and
    `why` says why, never with an account's name or an alias in it, since
    both are the person's own.

    Every entry has to be usable, or none is used. An alias that could not
    be one folder's name as it stands, empty, off one line, with a
    character a file name cannot hold, a dot or a space at an end, a name
    Windows keeps for a device, or longer than a pattern's folder may be,
    is refused rather than made safe, since two aliases made safe could
    become one name. So are two accounts given one alias, compared without
    case as Windows and a Mac compare folder names, since their documents
    would share a folder and Rename could not tell whose a file is, and
    one account named twice with two aliases, even two that differ only in
    their capitals, since which one a run used would depend on the map's
    order.

    The device names are Windows' whole list, COM0 to COM9 and LPT0 to
    LPT9 with the superscript ¹ ² ³ forms, and CONIN$ and CONOUT$ beside
    CON, PRN, AUX and NUL. storage.sanitize_component knows only the older
    part of it. Taking the rest there would rename a file a Mac or Linux
    already holds under such a name, so it is refused here, for aliases,
    which are new."""
    if raw is None or raw == {}:
        return {}, 0, ""
    if not isinstance(raw, dict):
        return {}, 0, "it is not a mapping of account names to the names files carry"
    import unicodedata
    from .run_reporting import on_one_line
    from .storage import account_name
    aliases: dict = {}
    place: dict = {}
    taken: dict = {}
    for n, (key, value) in enumerate(raw.items(), 1):
        if not isinstance(key, str) or not on_one_line(key):
            return {}, n, "its account's name holds a line break or another control character"
        account = account_name(key)
        if not account:
            return {}, n, "it names no account"
        if not isinstance(value, str):
            return {}, n, "its name is not text"
        if not on_one_line(value):
            return {}, n, "its name holds a line break or another control character"
        alias = unicodedata.normalize("NFC", value.strip())
        problem = _alias_problem(alias)
        if problem:
            return {}, n, problem
        if account in aliases:
            if aliases[account] != alias:
                return {}, n, ("it names the same account as entry %d, with another name"
                               % place[account])
            continue
        folded = alias.casefold()
        if folded in taken:
            return {}, n, ("it gives an account the name entry %d gives another account, and "
                           "their documents would share one folder" % place[taken[folded]])
        aliases[account] = alias
        place[account] = n
        taken[folded] = account
    return aliases, 0, ""


def _alias_problem(alias: str, kind: bool = False) -> str:
    """Why `alias`, already stripped and in NFC, cannot be a name a pattern
    writes as one folder, or "" when it can (read_account_aliases,
    read_kind_aliases)."""
    import unicodedata
    from .storage import FOLDER_MAX, _folder_name
    if not alias:
        return "its name is empty"
    if _folder_name(alias) != alias:
        return ("its name could not be a folder's name as it stands. A name may not hold "
                '/ \\ : * ? " < > or |, start or end with a dot or a space, be a name '
                "Windows keeps for a device such as CON, or be longer than %d characters"
                % FOLDER_MAX)
    if alias.split(".")[0].strip().upper() in _DEVICE_NAMES:
        return ("its name is one Windows keeps for a device, as it keeps CON, "
                "COM1 or CONIN$, and no folder can have it there")
    if kind and re.fullmatch(r"\d+ of \d+", alias, re.IGNORECASE):
        return ("its name reads as a part, such as 1 of 2, and a pattern with ({kind}) "
                "would make it a part marker Rename adds another to")
    if kind and PART_MARKER.search(alias):
        return ("its name holds a part marker such as (1 of 2), which Rename reads as "
                "one file of several and would add another to")
    if any(unicodedata.category(c) == "Cf" for c in alias):
        return ("its name holds an invisible character that changes how text "
                "is shown, a right-to-left mark say, so the folder would not "
                "read as it was written")
    return ""


def set_kind_aliases(aliases) -> None:
    """The names {kind} renders for this run, as read_kind_aliases took
    them, {} for none. load_config sets them for every config it reads."""
    global _KIND_ALIASES
    _KIND_ALIASES = dict(aliases or {})
    # A name of the person's own is text they typed, and it becomes part of
    # every file name, which a run prints. It is kept out of a diagnostic file
    # and a recording as the owner's name is, by its uncommon words (#300).
    from .redact import set_private_alias_words
    set_private_alias_words(_KIND_ALIASES.values())


def kind_aliases() -> dict:
    """The kind names this run names files with (set_kind_aliases)."""
    return dict(_KIND_ALIASES)


def kind_alias_of(kind: str, aliases: Optional[dict] = None) -> str:
    """The name {kind} renders for `kind`, its alias when the map names it,
    compared without case and around spaces, else the kind as it is.
    `aliases` left out is this run's map."""
    mapped = _KIND_ALIASES if aliases is None else aliases
    if not kind or not mapped:
        return kind
    return mapped.get(_kind_key(kind), kind)


def _kind_key(kind: str) -> str:
    import unicodedata
    return " ".join(unicodedata.normalize("NFC", str(kind)).split()).casefold()


def kind_aliases_of(cfg) -> tuple:
    """Which map of kind names a config names files with, as (key, map).

    Its own kind_aliases when it has one, else shared_kind_aliases, the way
    an app's own filename_pattern wins over the shared one. The two are
    never mixed, since two maps that each keep every kind apart could give
    two kinds one name together. An own map that is {} or null is none.
    An own map that cannot be used is still the one chosen, so a run stops
    on it and never quietly takes the shared names instead."""
    own = cfg.get(KIND_ALIASES_KEY)
    if own is not None and own != {}:
        return KIND_ALIASES_KEY, own
    shared = cfg.get(SHARED_KIND_ALIASES_KEY)
    if shared is not None and shared != {}:
        return SHARED_KIND_ALIASES_KEY, shared
    return KIND_ALIASES_KEY, own


def read_kind_aliases(raw) -> tuple:
    """kind_aliases as a config holds them, read for naming (#300).

    Returns (aliases, entry, why) as read_account_aliases does: `aliases`
    maps each kind, compared without case, to the name {kind} renders, and
    is {} for none and for a map that cannot be used, `entry` is the place
    of the first entry that keeps it from being used, 0 for the map as a
    whole, and `why` says why.

    Every entry has to be usable, or none is used, and a name is held to
    the rules an account's alias is (_alias_problem). Two kinds given one
    name are refused, compared without case, since a pattern that tells
    kinds apart by {kind} would put both in one folder. One kind named
    twice with two names is refused, as the name a run used would depend
    on the map's order. Two kinds may swap their names, as two accounts
    may, since each file is still named for its own record."""
    if raw is None or raw == {}:
        return {}, 0, ""
    if not isinstance(raw, dict):
        return {}, 0, "it is not a mapping of kinds to the names files carry"
    import unicodedata
    from .run_reporting import on_one_line
    aliases: dict = {}
    place: dict = {}
    taken: dict = {}
    for n, (key, value) in enumerate(raw.items(), 1):
        if not isinstance(key, str) or not on_one_line(key):
            return {}, n, "its kind holds a line break or another control character"
        kind = _kind_key(key)
        if not kind:
            return {}, n, "it names no kind"
        if not isinstance(value, str):
            return {}, n, "its name is not text"
        if not on_one_line(value):
            return {}, n, "its name holds a line break or another control character"
        alias = unicodedata.normalize("NFC", value.strip())
        problem = _alias_problem(alias, kind=True)
        if problem:
            return {}, n, problem
        if kind in aliases:
            if aliases[kind] != alias:
                return {}, n, ("it names the same kind as entry %d, with another name"
                               % place[kind])
            continue
        folded = alias.casefold()
        if folded in taken:
            return {}, n, ("it gives a kind the name entry %d gives another kind, and %s"
                           % (place[taken[folded]], KIND_NAMES_CLASH))
        aliases[kind] = alias
        place[kind] = n
        taken[folded] = kind
    return aliases, 0, ""


def set_kind_filename_patterns(patterns) -> None:
    """The per-kind file naming patterns for this run (#340), as
    read_kind_filename_patterns took them, {} for none. load_config sets
    them for every config it reads."""
    global _KIND_FILENAME_PATTERNS
    _KIND_FILENAME_PATTERNS = dict(patterns or {})


def kind_filename_patterns() -> dict:
    """The per-kind file naming patterns this run uses."""
    return dict(_KIND_FILENAME_PATTERNS)


def kind_filename_pattern_of(kind: str, patterns: Optional[dict] = None) -> str:
    """The pattern `kind_filename_patterns` gives `kind`, compared without
    case and around spaces, or "" when the map does not name it."""
    mapped = _KIND_FILENAME_PATTERNS if patterns is None else patterns
    if not kind or not mapped:
        return ""
    return mapped.get(_kind_key(kind), "")


def read_kind_filename_patterns(raw, *, allow_fixed_folders: bool = False) -> tuple:
    """kind_filename_patterns as a config holds them, read for naming (#340).

    Returns (patterns, entry, why) as read_kind_aliases does: `patterns`
    maps each kind, compared without case and around spaces, to its file
    naming pattern, and is {} for none and for a map that cannot be used;
    `entry` is the 1-based place of the first entry that keeps the map from
    being used, 0 for the map as a whole, and `why` says why.

    Every entry has to be usable, or none is used. Fixed-text folders (such
    as "Tax Documents/...") are allowed only when `allow_fixed_folders` is
    true (i.e. kind_folders is false), and each fixed folder is held to the
    same rules as an alias (_alias_problem). One kind named twice with two
    different patterns is refused, as the pattern used would depend on the
    map's order."""
    if raw is None or raw == {}:
        return {}, 0, ""
    if not isinstance(raw, dict):
        return {}, 0, "it is not a mapping of kinds to file naming patterns"
    from .run_reporting import on_one_line
    patterns: dict = {}
    place: dict = {}
    for n, (key, value) in enumerate(raw.items(), 1):
        if not isinstance(key, str) or not on_one_line(key):
            return {}, n, "its kind holds a line break or another control character"
        kind = _kind_key(key)
        if not kind:
            return {}, n, "it names no kind"
        if not isinstance(value, str):
            return {}, n, "its pattern is not text"
        if not on_one_line(value):
            return {}, n, "its pattern holds a line break or another control character"
        pat = value.strip()
        problem = check(pat, allow_fixed_folders=allow_fixed_folders, strict_folders=True)
        if problem:
            if (not allow_fixed_folders
                    and check(pat, allow_fixed_folders=True, strict_folders=True) is None):
                return {}, n, (
                    "%s; with kind_folders on, files are already inside their kind's "
                    "folder, so a fixed folder would nest them inside it twice" % problem
                )
            return {}, n, problem
        if kind in patterns:
            if patterns[kind] != pat:
                return {}, n, ("it names the same kind as entry %d, with another pattern"
                               % place[kind])
            continue
        patterns[kind] = pat
        place[kind] = n
    return patterns, 0, ""


def fields_of(record, *, date: str = "", summary: str = "", kind: str = "",
              provider: str = "", owner: str = "", part=None,
              receipts: bool = False, aliases: Optional[dict] = None,
              kinds: Optional[dict] = None) -> dict:
    """The naming fields for one document.

    `record` is the app's own record, an object or a dict, and anything it
    does not have is simply empty. The arguments are what the app passes
    today, and they win, because they are what today's names are built
    from and the defaults must not change a single one. {account} is the
    name account_aliases gives the record's account, from `aliases` or,
    left out, from the config the run loaded (#281), and the account as
    the record has it when no alias names it. {kind} is the name
    kind_aliases gives the kind, from `kinds` or, left out, from the config
    the run loaded (#300)."""
    def get(*names):
        for name in names:
            if isinstance(record, dict):
                v = record.get(name)
            else:
                v = getattr(record, name, None)
            if v not in (None, ""):
                return str(v)
        return ""

    d = date or get("date", "purchase_date")
    iso = _ISO.match(d or "")
    out = {
        "date": d,
        "year": iso.group(1) if iso else "",
        "month": iso.group(2) if iso else "",
        "provider": provider,
        "owner": owner,
        # A statement's kind is its category, Statement or Tax Document.
        # A receipt's is its document type, Receipt or Invoice.
        "kind": kind_alias_of(kind or (get("document_type", "category") if receipts
                                       else get("category", "document_type")), kinds),
        "summary": summary or get("summary"),
        "number": get("order_number", "document_id"),
        "account": alias_of(get("account"), aliases),
        "total": get("total"),
        "store": get("store_info"),
        "type": get("purchase_type"),
        "part": "%d of %d" % part if part and part[1] > 1 else "",
    }
    return out



def preview(pattern: str, record, *, provider: str, owner: str = "",
            receipts: bool = False, document_type: str = "",
            aliases: Optional[dict] = None, kinds: Optional[dict] = None,
            part: Optional[tuple] = None) -> str:
    """A document's name under `pattern`, the way a run would build it,
    without binding an app. For the control panel's preview. A pattern that
    puts files in folders gives the folders first, each followed by a /, as
    in "Chase/2026/2026-01-31 Chase Statement.pdf", inside the folder the
    document is filed in.

    Only for a pattern somebody wrote. Under the default the kind is what
    the app passed at the time, which is not in the record, and the name
    already on disk is the preview. `aliases` is the account's
    account_aliases as read_account_aliases takes them, {} or None for
    none, so a preview never uses a map some run loaded before, and
    `kinds` the account's kind_aliases as read_kind_aliases takes them."""
    from .storage import _render_pdf_filename, title_case
    date = ""
    summary = ""
    if isinstance(record, dict):
        date = str(record.get("date") or record.get("purchase_date") or "")
        summary = str(record.get("summary") or "")
    fields = fields_of(record, date=(date or "0000-00-00").strip(),
                       summary=title_case(summary or "Purchase"),
                       kind=document_type, provider=provider,
                       owner=(owner or "").strip(), part=part, receipts=receipts,
                       aliases=aliases or {}, kinds=kinds or {})
    name = _render_pdf_filename(pattern, fields)
    return "%s/%s" % (name.folder, name) if name.folder else str(name)


def fill_rates(records, receipts: bool = False) -> dict:
    """How many records fill each field, for the settings page. Counts
    only, the page shows them beside each field so nobody builds a
    pattern on one this provider never fills."""
    counts = dict.fromkeys(FIELDS, 0)
    n = 0
    for r in records or ():
        if not isinstance(r, dict):
            continue
        n += 1
        f = fields_of(r, receipts=receipts, provider="x", aliases={}, kinds={})
        for name in FIELDS:
            if name == "owner":
                continue
            if str(f.get(name) or "").strip():
                counts[name] += 1
    counts["provider"] = n
    return {"records": n, "filled": counts}
