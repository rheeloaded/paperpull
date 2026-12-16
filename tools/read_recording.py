"""Read a recording, so writing the site layer takes an afternoon.

A tester presses Record, clicks their way to a statement once, and sends
`recording.json`. That file is complete and it is JSON, which means four
hundred lines of braces describing fourteen clicks. This reads it back as
what the person did, what the site answered, and the lines to start the
site layer from.

    python tools/read_recording.py path/to/recording.json

A recording keeps a word off the page only when it is on PaperPull's fixed
word list, and writes any other as its shape, a for a letter and 9 for a
digit, so a link reading "Statement for Zorvex 0400" arrives as "Statement
for aaaaaa 9999". The lines this prints match such a name by its shape,
re.compile with that many letters and digits where the shape stands, and
say so, because a word that was not on the list is usually the account's
own and a site layer should not depend on it.

It also reads the file the way a tester should before attaching it
anywhere. What it adds is a second pair of eyes over the result, looking
for what the list is known to let through, a name made of ordinary words
like June Price, and for anything that is not on the list at all, which
would mean a value arrived by a route the list never saw or the file was
written before there was one.

Nothing here contacts the network and nothing is written. It prints.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "core"))

from paperpull_core.recorder import clean_structure, concerns  # noqa: E402,F401
from paperpull_core.words import is_shape  # noqa: E402

KIND = "paperpull-recording"

# What a locator's `how` means, in the order the recorder prefers them.
# The first three survive a site's next deploy. The last three are a
# warning as much as a locator.
HOW_IS_SOLID = ("role", "testid", "label")
HOW_IS_BRITTLE = ("id", "name", "text")

_CSS_NAME = re.compile(r"^[A-Za-z_][\w-]*$")


# -- reading the file ----------------------------------------------------------

def load(path) -> dict:
    """The report, or a ValueError saying what the file is instead."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise ValueError("could not read %s, %s" % (path, e))
    except ValueError as e:
        raise ValueError("%s is not JSON, %s" % (path, e))
    if not isinstance(data, dict):
        raise ValueError("%s does not hold a recording" % path)
    if data.get("kind") != KIND:
        raise ValueError("%s is a %s, not a recording. A Diagnose file is a "
                         "survey and this reads recordings."
                         % (path, data.get("kind") or "file of some other kind"))
    return data


def steps_of(report: dict) -> list:
    steps = report.get("steps")
    return [s for s in steps if isinstance(s, dict)] if isinstance(steps, list) else []


def requests_of(report: dict) -> list:
    reqs = report.get("requests")
    return [r for r in reqs if isinstance(r, dict)] if isinstance(reqs, list) else []


# -- what the person did -------------------------------------------------------

def locator_of(step) -> dict:
    """A step's locator, whatever the file actually holds there.

    A tester is told to delete anything in the file they do not like the
    look of, which means every value here has been through a text editor
    and none of them can be assumed."""
    if not isinstance(step, dict):
        return {}
    loc = step.get("locator")
    return loc if isinstance(loc, dict) else {}


def name_of(step: dict) -> str:
    """A control as a person reads it, for the walkthrough."""
    loc = locator_of(step)
    name = loc.get("name") or loc.get("value") or step.get("label") or ""
    return str(name).strip()


def describe(step: dict) -> str:
    """One line saying what happened, in English."""
    loc = locator_of(step)
    how = loc.get("how")
    role = str(loc.get("role") or "").strip()
    name = name_of(step)
    what = role or {"testid": "control", "label": "field", "id": "control",
                    "name": "field", "text": "control"}.get(how, "control")
    called = ' called "%s"' % name if name else ""
    action = step.get("action")

    if action == "click":
        if how == "unresolved":
            return "clicked a %s with no name the page would answer to" % (
                loc.get("tag") or "control")
        return "clicked the %s%s" % (what, called)
    if action == "select":
        option = step.get("option") or ""
        chose = ' and chose "%s"' % option if option else " and chose an option"
        return "opened the dropdown%s%s" % (called, chose)
    if action == "check":
        return "%s the box%s" % ("ticked" if step.get("checked") else "cleared",
                                 called)
    if action == "fill":
        return "typed into the field%s (the text itself is not recorded)" % called
    if action == "submit":
        return "submitted the form%s" % called
    return "%s%s" % (action or "did something", called)


def effects(step: dict) -> list:
    """What the site did about it."""
    eff = step.get("effect") if isinstance(step, dict) else None
    eff = eff if isinstance(eff, dict) else {}
    out = []
    if eff.get("navigated"):
        landed = eff.get("landed_on") or ""
        out.append("the page moved to %s" % landed if landed else "the page moved")
    if eff.get("new_tab"):
        out.append("a new tab opened%s" % (
            " and it was NOT on the provider's site"
            if eff.get("new_tab_off_host") else ""))
    if eff.get("download"):
        got = eff.get("download_name") or ""
        if got and shaped(got):
            out.append('a file downloaded, its name shaped "%s"' % got)
        else:
            out.append("a file downloaded%s" % (', called "%s"' % got if got else ""))
        source = eff.get("download_from")
        if isinstance(source, str) and source:
            names = eff.get("download_query_keys")
            names = [str(n) for n in names] if isinstance(names, list) else []
            out.append("it came from %s%s%s" % (
                source,
                " with the parameters %s" % ", ".join(names) if names else "",
                ", NOT on the provider's site" if eff.get("download_off_host") is True else ""))
    if eff.get("printed"):
        out.append("the page asked the browser to print")
    try:
        n = int(eff.get("requests") or 0)
    except (TypeError, ValueError):
        n = 0
    if n:
        out.append(_plural(n, "request") + " to the provider")
    return out


# -- the lines to start from ---------------------------------------------------

def _lit(value) -> str:
    """A Python string literal. json.dumps escapes what Python escapes."""
    return json.dumps(str(value))


# A name's runs, letters, digits, spaces and single marks, which is how a
# shape is read back. A run of a or of 9 is where a word stood that was not
# on the word list.
_RUNS = re.compile(r"[^\W\d_]+|\d+|\s+|.", re.S)


def shaped(text) -> bool:
    """Whether a name holds a word that was not on the list."""
    return any(is_shape(r) for r in _RUNS.findall(str(text or "")))


def pattern(text) -> str:
    """A regular expression for what a shaped name stood for, that many
    letters or digits where each shape stands and the rest as written."""
    out = []
    for r in _RUNS.findall(str(text or "")):
        if r.isspace():
            out.append(r"\s+")
        elif is_shape(r):
            out.append((r"\d{%d}" if r[0] == "9" else r"[^\W\d_]{%d}") % len(r))
        else:
            out.append(re.escape(r))
    return "^%s$" % "".join(out)


def _name(text) -> str:
    """A name as a literal, or as a pattern when part of it was shaped."""
    return "re.compile(%s)" % _lit(pattern(text)) if shaped(text) else _lit(text)


def _before_shape(text) -> str:
    """What a shaped value says before its first shape, for a prefix match."""
    head = []
    for r in _RUNS.findall(str(text or "")):
        if is_shape(r):
            break
        head.append(r)
    return "".join(head)


def _attribute(attr: str, value) -> str:
    """A locator by an attribute's value. CSS has no patterns, so a shaped
    value is matched on the part before its first shape, or not at all."""
    value = str(value)
    if not shaped(value):
        if attr == "id" and _CSS_NAME.match(value):
            return "page.locator(%s)" % _lit("#" + value)
        return "page.locator(%s)" % _lit("[%s=%s]" % (attr, json.dumps(value)))
    head = _before_shape(value)
    if len(head) >= 3:
        return "page.locator(%s)" % _lit("[%s^=%s]" % (attr, json.dumps(head)))
    return ("# the %s is mostly words that are not on the list, %s, so find "
            "the control another way" % (attr, json.dumps(value)))


def locator_code(step: dict) -> str:
    """The Playwright expression for a step's control, or a comment saying
    why there is not one."""
    loc = locator_of(step)
    how = loc.get("how")
    value = loc.get("value") or ""
    if how == "role":
        return "page.get_by_role(%s, name=%s)" % (_lit(loc.get("role") or ""),
                                                  _name(loc.get("name") or ""))
    if how == "testid":
        return "page.get_by_test_id(%s)" % _name(value)
    if how == "label":
        return "page.get_by_label(%s)" % _name(value)
    if how in ("id", "name"):
        return _attribute(how, value)
    if how == "text":
        return "page.get_by_text(%s)" % _name(value)
    return "# no stable locator, the control was a bare <%s>" % (loc.get("tag") or "?")


def step_code(step: dict) -> str:
    """The whole line, locator and act."""
    base = locator_code(step)
    if base.startswith("#"):
        return base
    action = step.get("action") if isinstance(step, dict) else None
    if action == "select":
        option = step.get("option") or ""
        if shaped(option):
            # select_option takes no pattern.
            return ("%s.select_option(...)  # the option read %s, a shape, so "
                    "choose it by what it holds" % (base, _lit(option)))
        return "%s.select_option(label=%s)" % (base, _lit(option))
    if action == "check":
        return "%s.%s()" % (base, "check" if step.get("checked") else "uncheck")
    if action == "fill":
        return '%s.fill(...)  # the tester typed here, the text was not recorded' % base
    if action == "submit":
        return '%s.press("Enter")' % base
    return "%s.click()" % base


# -- what to look at before this goes anywhere ---------------------------------

# -- what the maintainer is told ----------------------------------------------

def notes(report: dict) -> list:
    """What the recording says about itself, for the maintainer."""
    out = []
    steps, reqs = steps_of(report), requests_of(report)
    if not steps:
        out.append("No steps. The page was probably replaced between Record "
                   "and the first click, so the capture script went with it. "
                   "Ask for another recording.")
    brittle = [s for s in steps if locator_of(s).get("how") in HOW_IS_BRITTLE]
    unresolved = [s for s in steps if locator_of(s).get("how") == "unresolved"]
    if unresolved:
        out.append("%s landed on a control with no name the page would "
                   "answer to. This provider needs a different approach for "
                   "those, a container and a position within it, or a request "
                   "made directly." % _plural(len(unresolved), "step"))
    if brittle:
        out.append("%s rests on an id, a name attribute or visible text. "
                   "Those break on the site's next deploy, so prefer a role "
                   "or a label where the page offers one."
                   % _plural(len(brittle), "step"))
    blocked = [s for s in steps if s.get("guard_allows") is False]
    if blocked:
        out.append("%s would be refused by this app's control guard as it "
                   "stands. Either the guard needs the control's name adding, "
                   "or the tester clicked something the app should not. Read "
                   "those names before changing anything."
                   % _plural(len(blocked), "step"))
    # The locator and the label only. Every `fill` step carries the word
    # [REDACTED] where a value would be, and that is the recorder keeping
    # its promise, not a name that came through masked.
    def masked(s):
        return "[REDACTED]" in json.dumps([locator_of(s), s.get("label")],
                                          default=str)

    if any(masked(s) for s in steps):
        out.append("Some control names came through masked. The real page text "
                   "differs from what is printed here, so match on the part "
                   "that is not masked.")
    if any(shaped(name_of(s)) or shaped(s.get("option") or "") for s in steps):
        out.append("Some control names hold words that are not on PaperPull's "
                   "word list, written as their shape, a for a letter and 9 "
                   "for a digit. The lines below match those parts by their "
                   "shape. Loosen them before using them, since a word that "
                   "was not on the list is usually the account's own.")
    dropped = report.get("dropped") or {}
    if isinstance(dropped, dict):
        if dropped.get("malformed"):
            out.append("%s arrived in a shape the recorder does not accept "
                       "and was thrown away. One or two is a page's own "
                       "scripts. A lot of them is worth asking about."
                       % _plural(dropped["malformed"], "event"))
        if dropped.get("sign_in_seen"):
            out.append("A field for a password or a code showed while this "
                       "ran, and no request was read after it. Ask for a "
                       "recording begun after the sign-in.")
        elif dropped.get("sign_in_request"):
            out.append("%s came from a sign-in page or went to a sign-in or "
                       "token address. What they sent and what came back was "
                       "not read. If the list is among them, ask for a "
                       "recording begun after the sign-in."
                       % _plural(dropped["sign_in_request"], "request"))
        if dropped.get("unnoted_request"):
            out.append("%s was not seen being sent, as one is that was on "
                       "its way when the recording began. Nothing it sent or "
                       "got was read."
                       % _plural(dropped["unnoted_request"], "request"))
        if dropped.get("off_host_request"):
            out.append("%s went somewhere other than the provider and were "
                       "counted, not described."
                       % _plural(dropped["off_host_request"], "request"))
    if any((s.get("effect") or {}).get("printed") for s in steps):
        out.append("A step made the page call window.print(). The receipt "
                   "here is printed, not downloaded, so render it with CDP "
                   "printToPDF and never press the site's own Print button. "
                   "Note which control did it.")
    if not reqs and steps:
        out.append("No JSON or PDF came back from the provider on any step, so "
                   "this site is likely rendered on the server. Read the page, "
                   "do not look for an API.")
    return out


# -- printing ------------------------------------------------------------------

def _plural(n: int, word: str) -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _wrap(text: str, width: int = 74, indent: str = "  ") -> list:
    words, line, out = text.split(), "", []
    for w in words:
        if line and len(line) + 1 + len(w) > width:
            out.append(indent + line)
            line = w
        else:
            line = (line + " " + w) if line else w
    if line:
        out.append(indent + line)
    return out


def outline(structure) -> list:
    """A step's page shape as an indented outline, one element a line.

    Everything in a shape is a word off the recorder's lists, a count or
    a yes or no, so this prints it all. The control that was pressed is
    marked with an arrow, so the path down to it and the neighbors at
    each level read the way a selector gets written."""
    # Through the recorder's own check first. A file edited by hand, or
    # one from before a field existed, carried a count as a string and
    # the outline raised on it.
    structure = clean_structure(structure)
    if structure is None:
        return []
    lines = []

    def walk(node, depth):
        bits = [str(node.get("tag") or "other")]
        if node.get("role"):
            bits.append("role=%s" % node["role"])
        if node.get("attrs"):
            bits.append("[%s]" % " ".join(str(a) for a in node["attrs"]))
        if node.get("data_other"):
            bits.append("+%d data-*" % node["data_other"])
        if node.get("other_attrs"):
            bits.append("+%d other" % node["other_attrs"])
        bits.append("%d child%s" % (node.get("child_count", 0),
                                    "" if node.get("child_count") == 1
                                    else "ren"))
        if node.get("shadow"):
            bits.append("shadow root")
        if node.get("text"):
            bits.append("has text")
        if not node.get("visible"):
            bits.append("hidden")
        mark = "-> " if node.get("target") else "   "
        lines.append("%s%s%s" % (mark, "  " * depth, " ".join(bits)))
        for child in node.get("children") or []:
            if isinstance(child, dict):
                walk(child, depth + 1)
        if node.get("more"):
            lines.append("   %s... %d more not shown" % ("  " * (depth + 1),
                                                         node["more"]))

    walk(structure["root"], 0)
    if structure.get("truncated"):
        lines.append("   (cut short at %s elements, the page had more)"
                     % structure.get("nodes", "?"))
    return lines


def render(report: dict) -> str:
    steps, reqs = steps_of(report), requests_of(report)
    by_step = {}
    for r in reqs:
        by_step.setdefault(r.get("step"), []).append(r)

    L = []
    L.append("%s, recorded %s" % (report.get("provider") or "an unnamed provider",
                                  report.get("recorded_at") or "at an unknown time"))
    L.append("%d step(s), %d provider request(s)" % (len(steps), len(reqs)))
    L.append("")

    L.append("WHAT THE PERSON DID")
    L.append("")
    if not steps:
        L.append("  Nothing was recorded.")
    for s in steps:
        L.append("  %3s  %s" % (s.get("i", ""), describe(s)))
        for e in effects(s):
            L.append("       %s" % e)
    L.append("")

    if reqs:
        L.append("WHAT THE SITE ANSWERED")
        L.append("")
        for i in sorted(by_step, key=lambda k: -1 if not isinstance(k, int) else k):
            for r in by_step[i]:
                L.append("  step %s  %s %s  ->  %s%s" % (
                    "?" if not isinstance(i, int) else i,
                    r.get("method") or "GET", r.get("url") or "",
                    r.get("status"),
                    "  (another host, asked by the provider's page)"
                    if r.get("on_the_providers_own_site") is False else ""))
                if r.get("query"):
                    L.append("          query  %s" % r["query"])
                if isinstance(r.get("query_keys"), list) and r["query_keys"]:
                    L.append("          parameters  %s"
                             % ", ".join(str(k) for k in r["query_keys"]))
                if r.get("post_keys"):
                    L.append("          sent   %s" % ", ".join(r["post_keys"]))
                if isinstance(r.get("operation"), str) and r["operation"]:
                    L.append("          operation  %s" % r["operation"])
                if isinstance(r.get("batch"), int) and not isinstance(r.get("batch"), bool):
                    L.append("          a batch of %d call(s)" % r["batch"])
                    items = r.get("post_items")
                    for n, item in enumerate(items if isinstance(items, list) else []):
                        if not isinstance(item, dict):
                            continue
                        keys = item.get("keys")
                        keys = ", ".join(str(k) for k in keys) if isinstance(keys, list) else ""
                        L.append("            call %d  %s%s" % (
                            n, ("operation %s, " % item["operation"])
                            if isinstance(item.get("operation"), str) else "",
                            ("sent %s" % keys) if keys else
                            ("a %s" % item.get("kind") if item.get("kind") else "nothing named")))
                if r.get("shape"):
                    L.append("          shape  %s" % json.dumps(r["shape"]))
        L.append("")

    if steps:
        L.append("LINES TO START THE SITE LAYER FROM")
        L.append("")
        for s in steps:
            L.append("  %s" % step_code(s))
        L.append("")

    shaped = [s for s in steps if isinstance(s, dict) and s.get("structure")]
    if shaped:
        L.append("THE PAGE AROUND EACH STEP")
        L.append("")
        L.append("  Element kinds, attribute names and counts only, never a")
        L.append("  word or a value. The arrow is the control that was used.")
        L.append("")
        for s in shaped:
            L.append("  step %s  %s" % (s.get("i", "?"), describe(s)))
            L.extend("  " + line for line in outline(s["structure"]))
            L.append("")

    told = notes(report)
    if told:
        L.append("WORTH KNOWING BEFORE YOU WRITE IT")
        L.append("")
        for n in told:
            L.extend(_wrap(n))
            L.append("")

    worry = concerns(report)
    L.append("READ THESE BEFORE THE FILE GOES ANYWHERE PUBLIC")
    L.append("")
    if worry:
        L.append("  Each line below quotes what it found, so that you can go")
        L.append("  and look at it. That makes this section the one part of")
        L.append("  this output that must not be pasted anywhere.")
        L.append("")
        for w in worry:
            L.extend(_wrap(w))
            L.append("")
    else:
        L.append("  Nothing here matched what the word list is known to let")
        L.append("  through, or anything that is not on it. That is not the")
        L.append("  same as the file being clean, so read it through yourself")
        L.append("  as well.")
        L.append("")
    return "\n".join(L)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv else 2
    try:
        report = load(argv[0])
    except ValueError as e:
        print("%s" % e)
        return 1
    text = render(report)
    try:
        print(text)
    except UnicodeEncodeError:
        # An old Windows console cannot print what a provider named a button.
        sys.stdout.write(text.encode("ascii", "replace").decode("ascii") + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
