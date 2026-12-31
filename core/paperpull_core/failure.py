"""What the page looked like at the moment something failed.

A survey walks the page through the app's own code, so how much it can
see depends on how correct the app already is. On a provider that does
not work yet it says "found nothing" and stops, which is the same thing
the failing run said. That is why a new provider takes eight rounds.

This is the other half. It reads the page directly, asks it only the
questions the app's own selectors raise, and writes what it finds
without anybody having to know to ask for it.

SAFE BY CONSTRUCTION, NOT BY SCRUBBING

The first version of this file collected what looked useful and ran it
through redaction. A canary page carrying a distinctive fake secret in
every channel a browser offers proved that wrong. Eleven of twenty one
came out. A name through the page title. A street and a card tail
through the receipt's own text, because they are words and the masking
knew about digits. An element id and a class, straight out.

So nothing here is scrubbed. **Only these kinds of thing may leave.**

    an enum          a tag name from a fixed list, a CSS display value
    a boolean        was it on screen, was the page locked
    a bounded count  how many nodes matched, how many lines parsed
    a duration       how long a wait took
    a name we wrote  the key of an entry in the app's own FALLBACK table

Everything else the browser can give is denied. No page text, no title,
no attribute value, no id, no class except the handful of framework
words below, no URL, no console message, no log line. A field that is
not on the list does not reach the file, so a provider added tomorrow
cannot widen it by accident.

And on the way to the disk the whole file goes through the fixed word
list in paperpull_core.words, so a word that is not on it leaves as its
shape whichever field carried it. A request's path and the keys of an
answer were kept when they did not look like an id, and an account's id
made mostly of letters does not.

The one exception is proved rather than assumed. A class is the single
most diagnostic thing a framework leaks, and `div.modal.fade` was the
answer to a bug that cost a day. So the class is reduced to whichever
of a fixed vocabulary of layout words it contains, and the rest of it
is thrown away.

Held by test_failure_canary.py, which rebuilds that page and asserts
that none of its secrets comes out.

NOTHING HERE MAY RAISE

It runs when something has already gone wrong, and a diagnostic that
fails in the middle of a failure costs the round it was meant to save.
Every call is wrapped.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from .run_reporting import nothing_read, report_path_line
from .words import Fixed, _fixed_fields

# Playwright understands these on top of CSS and the browser does not, so
# a selector carrying one is a syntax error the moment it reaches
# querySelectorAll. Checked here without running anything, because the
# answer does not need a page.
PLAYWRIGHT_ONLY = (":has-text(", ":has(", ":text(", ":text-is(",
                   ":visible", ":nth-match(", ">>", ":light(", ":right-of(",
                   ":left-of(", ":above(", ":below(", ":near(")

# Playwright also accepts a selector that names its engine up front,
# text=Save or xpath=//a. Those are a prefix rather than a fragment, and
# a plain CSS attribute selector like [role=dialog] must not be mistaken
# for one, which is why this is anchored.
PLAYWRIGHT_ENGINES = ("text=", "xpath=", "css=", "id=", "role=",
                      "data-testid=", "data-test-id=", "internal:", "//")

# A tag name outside this list becomes "other". A custom element can be
# named after anything, including a company or a person.
SAFE_TAGS = frozenset("""
a abbr article aside b body button canvas caption col colgroup dd details
dialog div dl dt em fieldset figure footer form h1 h2 h3 h4 h5 h6 header
hr i iframe img input label legend li main nav ol optgroup option output
p picture pre section select small span strong sub summary sup svg table
tbody td textarea tfoot th thead time tr u ul video
""".split())

# The only words that may come out of a class attribute. Layout and state
# vocabulary that a framework writes and a person never does. A class of
# "customer-4821-panel" reduces to nothing at all.
SIGNAL_CLASSES = frozenset("""
modal dialog popup popover drawer sheet overlay backdrop scrim lightbox
fade show shown hide hidden visible invisible open opened close closed
collapse collapsed expand expanded active inactive disabled enabled
selected current loading spinner skeleton placeholder
sticky fixed absolute relative
container wrapper content inner outer header footer sidebar main
row column grid list item card panel table cell
tab tabs tabpanel menu dropdown accordion
print printable noprint screen-only print-only
""".split())

# What went wrong, as a word rather than as whatever the exception said.
# A message can carry a URL, an element's text, or an account number.
ERROR_KINDS = (
    ("timeout", ("timeout", "timed out", "exceeded")),
    ("navigation", ("navigation", "net::", "err_", "navigating")),
    ("detached", ("detached", "execution context", "destroyed", "closed")),
    ("selector", ("not a valid selector", "failed to execute 'queryselector",
                  "syntaxerror")),
    ("not_found", ("no element", "not found", "waiting for selector",
                   "resolved to 0")),
    ("blocked", ("intercepts pointer events", "not visible", "not enabled",
                 "not stable")),
)

_MAX_NODES = 5
# How many matches of a Playwright-dialect selector are looked at one
# by one, which is a round trip to the browser each.
_MAX_COUNTED = 30
_MAX_SELECTORS = 40
_MAX_COUNT = 100000


def error_kind(err) -> str:
    """One word for what went wrong. Never the message itself."""
    text = ""
    try:
        text = ("%s %s" % (type(err).__name__, err)).lower()
    except Exception:
        return "unknown"
    for kind, words in ERROR_KINDS:
        if any(w in text for w in words):
            return kind
    return "unknown"


def list_code(stop) -> str:
    """Which check stopped a list, in the fixed words the app's site layer
    gave the stop where it raised it (`code`, or `kind` in the apps that call
    it that), and never the stop's own text. Those words are cut to what a
    failure file takes for a step, lowercase and short. A stop given none is
    "stopped", and an error that is no list stop is named by error_kind."""
    code = getattr(stop, "code", getattr(stop, "kind", None))
    if not isinstance(code, str):
        return error_kind(stop)
    words = " ".join(re.sub(r"[^a-z]+", " ", re.sub(r"['\u2019]", "", code.lower())).split())
    if len(words) > 60:
        words = words[:61].rsplit(" ", 1)[0]
    return words if _STEP_RE.match(words) else "stopped"


def list_stop(code: str) -> dict:
    """What list_code said, as a failure file's `extra` carries it."""
    return {Fixed("list_stop"): Fixed(code)}


def playwright_only(selector: str) -> str:
    """The Playwright-only part of this selector, or "". """
    selector = (selector or "").strip()
    for engine in PLAYWRIGHT_ENGINES:
        if selector.startswith(engine):
            return engine
    for bad in PLAYWRIGHT_ONLY:
        if bad in selector:
            return bad
    return ""


def _count(value) -> int:
    """A count, bounded, or zero. Never a length that encodes a secret."""
    try:
        n = int(value)
    except (TypeError, ValueError, OverflowError):
        # Infinity comes through a binding as a float, and int() of it
        # raised, which cost a recording its whole shape.
        return 0
    return max(0, min(n, _MAX_COUNT))


def _tag(value) -> str:
    v = str(value or "").lower().strip()
    return v if v in SAFE_TAGS else "other"


def _classes(value) -> list:
    """Whichever layout words this class carries, and nothing else.

    Whole tokens. Splitting on hyphens as well would let a class of
    "customer-4821-panel" report itself as a panel, which leaks nothing
    because the word comes from the vocabulary below, and is still a
    sentence about an element that said no such thing."""
    words = str(value or "").lower().split()
    return [Fixed(w) for w in sorted(set(words) & SIGNAL_CLASSES)[:6]]


def _enum(value, allowed, fallback="other") -> str:
    """A word from a fixed list, so an owner's name never masks it."""
    v = str(value or "").lower().strip()
    return Fixed(v if v in allowed else fallback)


# Keys of a failure's extra that the summary looks up by name.
_READ_EXTRA_KEYS = frozenset(("postmortem", "parser"))


_DISPLAY = frozenset("""block inline inline-block flex inline-flex grid
inline-grid none contents table table-cell table-row list-item flow-root""".split())
_VISIBILITY = frozenset(("visible", "hidden", "collapse"))
_POSITION = frozenset(("static", "relative", "absolute", "fixed", "sticky"))
_OVERFLOW = frozenset(("visible", "hidden", "scroll", "auto", "clip"))


def _node(raw) -> dict:
    """One element, as shape and state only."""
    if not isinstance(raw, dict):
        return {}
    box = raw.get("box")
    box = [_count(box[0]), _count(box[1])] if isinstance(box, list) and len(box) == 2 else [0, 0]
    return _fixed_fields(
        tag=_tag(raw.get("tag")),
        signal_classes=_classes(raw.get("class")),
        has_id=bool(raw.get("has_id")),
        has_testid=bool(raw.get("has_testid")),
        role=_enum(raw.get("role"), _ROLES, "" if not raw.get("role") else "other"),
        box=box,
        display=_enum(raw.get("display"), _DISPLAY),
        visibility=_enum(raw.get("visibility"), _VISIBILITY),
        position=_enum(raw.get("position"), _POSITION),
        text_len=_count(raw.get("text_len")),
        on_screen=bool(raw.get("on_screen")),
    )


# An ARIA role is from a fixed vocabulary, so it is a word we could have
# written ourselves. Anything outside it becomes "other".
_ROLES = frozenset("""
alert alertdialog application article banner button cell checkbox columnheader
combobox complementary contentinfo definition dialog directory document feed
figure form grid gridcell group heading img link list listbox listitem log
main marquee math menu menubar menuitem menuitemcheckbox menuitemradio
navigation none note option presentation progressbar radio radiogroup region
row rowgroup rowheader scrollbar search searchbox separator slider spinbutton
status switch tab table tablist tabpanel term textbox timer toolbar tooltip
tree treegrid treeitem
""".split())


# Runs in the page. Plain CSS only, for the reason above. It returns
# more than leaves this module, and everything it returns is filtered
# above before it reaches the file.
_CENSUS_JS = r"""
(selectors) => {
  const onScreen = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el);
    return s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0';
  };
  const describe = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return {
      tag: el.tagName.toLowerCase(),
      class: (el.className || '').toString().slice(0, 200),
      has_id: !!el.id,
      has_testid: !!(el.getAttribute('data-testid') || el.getAttribute('data-test-id')),
      role: el.getAttribute('role') || '',
      box: [Math.round(r.width), Math.round(r.height)],
      display: s.display, visibility: s.visibility, position: s.position,
      text_len: (el.innerText || '').length,
      on_screen: onScreen(el)
    };
  };
  const out = [];
  for (const [name, sel] of selectors) {
    const entry = {name: name};
    let found;
    try {
      found = document.querySelectorAll(sel);
    } catch (e) {
      entry.evaluation = 'invalid_css_selector';
      out.push(entry);
      continue;
    }
    entry.matched = found.length;
    entry.visible = 0;
    entry.nodes = [];
    let i = 0;
    for (const el of found) {
      if (onScreen(el)) entry.visible += 1;
      if (i < 5) entry.nodes.push(describe(el));
      i += 1;
    }
    out.push(entry);
  }
  return out;
}
"""

_PAGE_STATE_JS = r"""
() => {
  const cs = (el) => el ? getComputedStyle(el) : {};
  const h = document.documentElement, b = document.body;
  const onScreen = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 80 || r.height < 80) return false;
    const s = getComputedStyle(el);
    return s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0';
  };
  let big = null, most = -1, visible = 0;
  for (const el of document.querySelectorAll('body *')) {
    if (!onScreen(el)) continue;
    visible += 1;
    const n = (el.innerText || '').length;
    if (n > most) { most = n; big = el; }
  }
  // Every open shadow root, since nothing above looks inside one, and the
  // controls of the page and of those roots, read for their names here and
  // only counted.
  const roots = [];
  const gather = (root) => {
    for (const e of root.querySelectorAll('*'))
      if (e.shadowRoot) { roots.push(e.shadowRoot); gather(e.shadowRoot); }
  };
  gather(document);
  const inRoots = (sel) => roots.reduce((n, r) => n + r.querySelectorAll(sel).length, 0);
  const both = (sel) => document.querySelectorAll(sel).length + inRoots(sel);
  const CONTROLS = 'a, button, [role=link], [role=button], [role=menuitem], [role=tab]';
  const controls = [...document.querySelectorAll(CONTROLS)];
  for (const r of roots) controls.push(...r.querySelectorAll(CONTROLS));
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el);
    return s.visibility !== 'hidden' && s.opacity !== '0';
  };
  let named = 0, namedShown = 0, statements = 0, documents = 0;
  for (const el of controls) {
    const name = (el.getAttribute('aria-label') || el.textContent || '').replace(/\s+/g, ' ').trim();
    if (!name || name.length > 120) continue;
    if (/^statements?\s*(&|and)\s*documents$/i.test(name)) {
      named += 1;
      if (shown(el)) namedShown += 1;
    }
    if (/\bstatements\b/i.test(name)) statements += 1;
    if (/\bdocuments\b/i.test(name)) documents += 1;
  }
  return {
    ready: document.readyState,
    html_overflow: cs(h).overflow,
    body_overflow: cs(b).overflow,
    body_scroll_height: b ? b.scrollHeight : 0,
    body_text_len: b ? (b.innerText || '').length : 0,
    visible_elements: visible,
    counts: {
      buttons: document.querySelectorAll('button, [role=button]').length,
      links: document.querySelectorAll('a[href]').length,
      dialogs: document.querySelectorAll('[role=dialog], [aria-modal=true]').length,
      iframes: document.querySelectorAll('iframe').length,
      inputs: document.querySelectorAll('input, select, textarea').length,
      passwords: document.querySelectorAll("input[type=password]").length,
      links_with_no_href: document.querySelectorAll('a:not([href]), [role=link]:not([href])').length,
      shadow_roots: roots.length,
      shadow_links: inRoots('a[href], [role=link]'),
      shadow_buttons: inRoots('button, [role=button]'),
      menu_items: both('[role=menuitem]'),
      collapsed_buttons: both('button[aria-expanded=false], [role=button][aria-expanded=false]'),
      statements_and_documents_controls: named,
      statements_and_documents_shown: namedShown,
      statements_controls: statements,
      documents_controls: documents
    },
    largest_visible: big ? {tag: big.tagName.toLowerCase(),
                            class: (big.className || '').toString().slice(0, 200),
                            text_len: (big.innerText || '').length} : null
  };
}
"""

# What _PAGE_STATE_JS counts, by the names it gives them.
#
# "links" counts a[href] alone, and Wells Fargo draws its links as an <a
# role=link> with no address, so a full page of them read as no link at
# all (#27). The rest say what else a page draws as links and buttons, what
# sits in an open shadow root, which nothing else here looks inside, what a
# menu holds, and how many controls of the page carry the words statements
# and documents, all as counts, so the next failure file answers where a
# documents link went.
_PAGE_COUNTS = ("buttons", "links", "dialogs", "iframes", "inputs", "passwords",
                "links_with_no_href", "shadow_roots", "shadow_links", "shadow_buttons",
                "menu_items", "collapsed_buttons", "statements_and_documents_controls",
                "statements_and_documents_shown", "statements_controls",
                "documents_controls")

_COUNT_ERRORS_JS = r"""
() => {
  if (window.__ppErrorCount !== undefined) return "already";
  window.__ppErrorCount = 0;
  window.__ppRejectCount = 0;
  window.addEventListener('error', () => { window.__ppErrorCount += 1; });
  window.addEventListener('unhandledrejection', () => { window.__ppRejectCount += 1; });
  return "installed";
}
"""


def watch_errors(page) -> None:
    """Count the page's own errors, for whenever this goes wrong.

    Counted and never read. An exception's message is written by the
    site and can carry anything that was on the page."""
    try:
        page.evaluate(_COUNT_ERRORS_JS)
    except Exception:
        pass


def census(page, selectors: Optional[dict]) -> list:
    """What the page says about each selector this app depends on.

    The name of each entry is the key the app wrote in its own FALLBACK
    table, so it is a word from the source and not from the account.
    The selector string itself is source-written too, and is kept
    because an engine mismatch is invisible without it."""
    if not isinstance(selectors, dict) or not selectors:
        return []
    pairs, out = [], []
    for name, sel in list(selectors.items())[:_MAX_SELECTORS]:
        name, sel = str(name)[:40], str(sel or "")
        bad = playwright_only(sel)
        if bad:
            # It cannot be asked inside the page, and Playwright itself
            # speaks that dialect, so it is counted through the locator
            # instead of skipped. The first failure file a tester sent
            # had exactly one selector in this state, and it was the one
            # that fetches the document, so the census said nothing about
            # the thing that had just failed (#33). Only the counts come
            # back, which is what every other entry carries.
            entry = {"name": name, "declared_engine": "playwright",
                     "evaluation": Fixed("counted_by_playwright"), "syntax": bad,
                     "note": "valid for page.locator, a syntax error "
                             "inside the page, so it is counted here"}
            try:
                loc = page.locator(sel)
                matched = int(loc.count())
                entry["matched"] = min(matched, _MAX_COUNTED)
                looked = min(matched, _MAX_COUNTED)
                seen = 0
                for i in range(looked):
                    try:
                        if loc.nth(i).is_visible():
                            seen += 1
                    except Exception:
                        break
                entry["visible"] = seen
                # So that "visible 0 of 40" is never read as "none of them"
                # when only the first few were looked at.
                entry["counted"] = looked
            except Exception as e:
                entry["evaluation"] = error_kind(e)
            out.append(_fixed_fields(**entry))
            continue
        pairs.append([name, sel])
    if pairs:
        try:
            got = page.evaluate(_CENSUS_JS, pairs) or []
        except Exception as e:
            out.append(_fixed_fields(name="(census)", evaluation=error_kind(e)))
            got = []
        if not isinstance(got, list):
            got = []
        # One answer per selector, in the order they were asked. The name
        # is the one this side sent, never the one that came back, since
        # any script on the page can change what an answer holds.
        for (name, _sel), raw in zip(pairs, got):
            if not isinstance(raw, dict):
                continue
            entry = {"name": name, "declared_engine": "css"}
            if raw.get("evaluation"):
                entry["evaluation"] = _enum(raw["evaluation"],
                                            ("invalid_css_selector",))
            else:
                entry["matched"] = _count(raw.get("matched"))
                entry["visible"] = _count(raw.get("visible"))
                entry["nodes"] = [_node(n) for n in (raw.get("nodes") or [])][:_MAX_NODES]
            out.append(_fixed_fields(**entry))
    return out


class PageFacts(dict):
    """The page and its selectors as page_facts() read them. write_failure
    takes only these, so what it writes in place of a read of the page has
    been through the same reads, never a dict made some other way."""


def page_facts(page, selectors: Optional[dict]) -> PageFacts:
    """The page and its selectors, read now as write_failure reads them, to
    be written later through its page_facts."""
    return PageFacts(page=page_state(page), selectors=census(page, selectors))


def page_state(page) -> dict:
    """The page itself, as counts and enums."""
    try:
        raw = page.evaluate(_PAGE_STATE_JS)
    except Exception as e:
        return _fixed_fields(evaluation=error_kind(e))
    if not isinstance(raw, dict):
        return {}
    counts = raw.get("counts") if isinstance(raw.get("counts"), dict) else {}
    big = raw.get("largest_visible")
    largest = _node(dict(big, on_screen=True)) if isinstance(big, dict) else None
    state = _fixed_fields(
        ready=_enum(raw.get("ready"), ("loading", "interactive", "complete")),
        html_overflow=Fixed(_enum(raw.get("html_overflow"), _OVERFLOW)),
        body_overflow=Fixed(_enum(raw.get("body_overflow"), _OVERFLOW)),
        body_scroll_height=_count(raw.get("body_scroll_height")),
        body_text_len=_count(raw.get("body_text_len")),
        visible_elements=_count(raw.get("visible_elements")),
        # The names the page was asked about, never whatever keys came back.
        counts={Fixed(k): _count(counts.get(k)) for k in _PAGE_COUNTS},
        largest_visible=largest,
        anything_visible=largest is not None,
    )
    for key, js in (("page_errors", "__ppErrorCount"),
                    ("page_rejections", "__ppRejectCount")):
        try:
            state[Fixed(key)] = _count(page.evaluate("() => window.%s || 0" % js))
        except Exception:
            pass
    return state


def postmortem(page, node_selector: str = "", saved_bytes: int = 0,
               expected_bytes: int = 0) -> dict:
    """Why a rendered document came out wrong.

    "989 bytes" tells a maintainer nothing. "the block it kept measured
    nought by nought while the page behind it was locked" is two bugs at
    once."""
    out = _fixed_fields(saved_bytes=_count(saved_bytes), expected_at_least=_count(expected_bytes))
    if not node_selector or playwright_only(node_selector):
        return out
    try:
        raw = page.evaluate(
            "(sel) => {" + """
              let best = null, most = -1;
              for (const el of document.querySelectorAll(sel)) {
                const n = (el.innerText || '').length;
                if (n > most) { most = n; best = el; }
              }
              if (!best) return null;
              const r = best.getBoundingClientRect();
              const s = getComputedStyle(best);
              return {tag: best.tagName.toLowerCase(),
                      class: (best.className || '').toString().slice(0, 200),
                      box: [Math.round(r.width), Math.round(r.height)],
                      scroll_height: best.scrollHeight,
                      display: s.display, visibility: s.visibility,
                      position: s.position,
                      text_len: (best.innerText || '').length,
                      on_screen: true};
            }""", node_selector)
    except Exception as e:
        out[Fixed("evaluation")] = error_kind(e)
        return out
    if isinstance(raw, dict):
        kept = _node(raw)
        kept[Fixed("scroll_height")] = _count(raw.get("scroll_height"))
        out[Fixed("kept")] = kept
    else:
        out[Fixed("kept")] = None
    return out


def parser_counts(candidates: int = 0, accepted: int = 0,
                  rejected: Optional[dict] = None) -> dict:
    """Why the lines on a document did not become items.

    A count of what was thrown away and why says the same thing quoting
    the lines would, and says it without any of them. A parser that
    insisted on a currency sign against a till that prints none reads as
    twelve candidates, nothing accepted, twelve with no currency sign."""
    out = _fixed_fields(candidates=_count(candidates), accepted=_count(accepted))
    if isinstance(rejected, dict):
        out[Fixed("rejected")] = {
            re.sub(r"[^a-z0-9 ]+", " ", str(k).lower()).strip()[:40]: _count(v)
            for k, v in list(rejected.items())[:12]}
    return out


# The words an app may use to say what it was doing. A step is lowercase
# prose written in the source, "open the receipt", and this keeps it that
# way. A capital is what tells it from a sentence off a page, which is
# why the value is matched before it is lowered and not after.
_STEP_RE = re.compile(r"^[a-z][a-z ]{2,60}$")


def _step(value) -> str:
    v = re.sub(r"\s+", " ", str(value or "")).strip()
    return v if _STEP_RE.match(v) else "unnamed step"


_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.]{1,12})?$")


def app_version() -> str:
    """Which build wrote this file, or "" when there is no way to tell.

    The first failure files sent in carried an empty version, because it
    was a parameter no app passed, and that is the one field that says
    what a tester was running. So it is worked out here instead of being
    asked for forty-eight times.

    The panel puts it in the environment when it starts a run, which
    covers a tester, and a checkout is found by the VERSION file above
    the app. It has to look like a version or it is not used, since this
    goes in a file somebody posts in public.
    """
    import os
    from pathlib import Path
    found = (os.environ.get("PAPERPULL_VERSION") or "").strip()
    if not _VERSION_RE.match(found):
        found = ""
        here = Path(__file__).resolve()
        for base in [Path.cwd()] + list(here.parents)[:6]:
            try:
                text = (base / "VERSION").read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if _VERSION_RE.match(text):
                found = text
                break
    return found[:20]


class RunFailure:
    """The first failure file of a run that may need to add a later stop."""

    def __init__(self):
        self._path = None
        self._first = None


def write_failure(diagnostics_dir, command: str, step: str, reason: str = "",
                  page=None, selectors=None, provider: str = "",
                  version: str = "", error=None, extra=None, journal=None,
                  requests=None, identity=None,
                  say=print, kind: str = "paperpull-failure",
                  stem: str = "failure", note: str = "", told=None,
                  page_facts=None, run_file=None, is_safe_url=None,
                  **ignored) -> Optional[str]:
    """One file, written where the run already writes everything else.

    `step` and `reason` are written by the app, in its own source, and
    must never be built from anything the page said. An exception goes
    in `error` and becomes one word.

    `page_facts` is the page as page_facts() read it earlier in the run,
    written in place of a read of `page` now. Anthem's Run All reads its
    page where the EOB list would not open, reads its other lists, and
    writes the file at its end, when the tab shows the last of those. Such
    facts went through the same reads and leave through the same word list
    as a read made now. Anything but what page_facts() made is refused, and
    the page is not read in its place.

    `page` is read only while it shows an address the app reads (#453),
    asked before the read and again after it, as a tab can leave while it
    is read. The check is `is_safe_url`, or the one `requests` was made
    with, and with neither the page is not read. A page that was not read
    leaves no page state and no selector counts, and the file says so
    under "extra" and in its summary.

    With a RunFailure, a later stop updates the first file in place. The
    first report was already through the word list and is kept as it was.

    Returns the path, or None if even this could not be done, which is
    not a reason to fail a run that was failing anyway."""
    from pathlib import Path
    from .words import shape_tree, words_for
    try:
        version = str(version or "").strip()
        report = {
            "kind": kind,
            "schema": 2,
            "provider": str(provider)[:40],
            # Ours, a version and a time, which would otherwise leave as
            # the shape of their digits like anything else.
            "version": Fixed(version[:20] if _VERSION_RE.match(version)
                             else app_version()),
            "at": Fixed(time.strftime("%Y-%m-%dT%H:%M:%S")),
            "command": re.sub(r"[^a-z-]+", "", str(command).lower())[:20] or "run",
            "step": _step(step),
            "reason": _step(reason) if reason else "",
        }
        # On PaperPull Server, whether the sign-in window draws on a graphics
        # chip, since a site that takes a browser without one for an
        # automated one refuses the sign-in and says nothing of why.
        try:
            from .browser import server_graphics
            graphics = server_graphics()
        except Exception:
            graphics = ""
        if graphics:
            report["graphics"] = Fixed(graphics)
        if error is not None:
            report["error"] = error_kind(error)
        if page_facts is not None:
            if isinstance(page_facts, PageFacts):
                if isinstance(page_facts.get("page"), dict):
                    report["page"] = page_facts["page"]
                if isinstance(page_facts.get("selectors"), list):
                    report["selectors"] = page_facts["selectors"]
        elif page is not None:
            facts = read_tab(page, selectors,
                             is_safe_url or getattr(requests, "_is_safe", None))
            if facts is None:
                extra = _tab_not_read(extra)
            else:
                if isinstance(facts.get("page"), dict):
                    report["page"] = facts["page"]
                if isinstance(facts.get("selectors"), list):
                    report["selectors"] = facts["selectors"]
        if isinstance(extra, dict):
            # The keys the summary reads by name are the code's own.
            report["extra"] = _only_safe({Fixed(k) if k in _READ_EXTRA_KEYS else k: v
                                          for k, v in extra.items()})
        if identity is not None:
            # A document that was saved and then refused is the one
            # failure that leaves a plausible file behind, so the reason
            # has to be written down where a reader will find it rather
            # than inferred from a run that looked like it worked. The
            # verdict reports field names and outcomes, never a value.
            try:
                report["identity"] = (identity.report()
                                      if hasattr(identity, "report")
                                      else _only_safe(identity))
            except Exception:
                pass
        if requests is not None:
            # The eleven apps that drive an API declare no selectors, so
            # the census above has nothing to say about them. This is
            # their half of it.
            try:
                report["requests"] = requests.report()
            except Exception:
                pass
        if journal is not None:
            # The census says what the page looked like when the run
            # gave up. This says what it looked like on the way there,
            # which is the only thing that can speak for a layer the run
            # never reached.
            try:
                report["journal"] = journal.report()
            except Exception:
                pass
        report["note"] = Fixed(note or (
            "Written automatically because a step failed. It holds counts "
            "and states and no text from the page, so there is nothing in "
            "it from your account. Read it through before attaching it."))

        out = run_file._path if run_file is not None else None
        updating = out is not None
        if not updating:
            out = Path(diagnostics_dir) / ("%s-%s-%s.json" % (
                stem, report["command"], time.strftime("%Y%m%d-%H%M%S")))
        out.parent.mkdir(parents=True, exist_ok=True)
        from .storage import atomic_write_text
        # Extra can mix app field names with keys an app shaped from the
        # page. Keep its key handling and mask the owner's name in values.
        words = words_for(provider)
        report = {k: shape_tree(v, words, depth=1, full_list=True, mask_owner_keys=k != "extra")
                  for k, v in report.items()}
        if updating:
            report["first_failure"] = run_file._first
        atomic_write_text(out, json.dumps(report, indent=2))
        if updating:
            return str(out)
        if run_file is not None:
            run_file._path, run_file._first = out, report
    except Exception:
        return None
    try:
        say("")
        for line in (told(out) if callable(told) else (
                "  This run wrote a file about what went wrong:",
                report_path_line(out),
                "  It holds counts and states and no text from your account, so",
                "  there is nothing in it from your statements or receipts.")):
            say(line)
    except Exception:
        pass
    return str(out)


def _only_safe(value, depth: int = 0):
    """Numbers, booleans and words we wrote. Nothing else gets through.

    An app that starts handing this a page's text does not widen the
    file, it loses the field."""
    if depth > 4:
        return None
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int):
        return _count(value)
    if isinstance(value, float):
        return round(float(value), 3)
    if isinstance(value, str):
        # Only a word an app could have written in its own source.
        if not _STEP_RE.match(value.lower().strip()):
            return None
        shortened = value[:60]
        return Fixed(shortened) if isinstance(value, Fixed) else shortened
    if isinstance(value, dict):
        out = {}
        for k, v in list(value.items())[:20]:
            raw = str(k)
            if not isinstance(k, Fixed) and not re.fullmatch(r"[a-z][a-z0-9_ ]*", raw):
                # A page's "Custom Cash" could look like one of our
                # keys after conversion to snake case (#103).
                from .words import shape_label
                raw = shape_label(raw)
            key = re.sub(r"[^a-z0-9_]+", "_", raw.lower())[:40]
            if isinstance(k, Fixed):
                key = Fixed(key)
            # Kept as null rather than dropped, so a reader can see that
            # a field was offered and refused instead of wondering where
            # it went.
            out[key] = _only_safe(v, depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [_only_safe(v, depth + 1) for v in list(value)[:20]]
    return None


def summarize(report: dict) -> list:
    """What a reader should notice first, in sentences.

    It reads a failure file back, which a person may have edited or a disk
    cut short, so any field can hold any type. Each part reads its own
    fields in a guard of its own, and a part that cannot read them says
    nothing rather than taking every other part's sentences with it."""
    said = []
    if not isinstance(report, dict):
        return said
    from .api_census import summarize as _requests_said
    from .identity import summarize as _identity_said
    from .journal import summarize as _journal_said
    parts = (
        _tab_said,
        _selectors_said,
        _page_said,
        _kept_said,
        lambda r: _identity_said(r.get("identity") or {}),
        lambda r: _requests_said(r.get("requests") or {}),
        lambda r: _journal_said(r.get("journal") or {}),
        _parser_said,
    )
    for part in parts:
        try:
            said.extend(s for s in part(report) if isinstance(s, str))
        except Exception:
            pass
    return said[:20]


def _selectors_said(report: dict) -> list:
    said = []
    entries = [e for e in (report.get("selectors") or []) if isinstance(e, dict)]
    page = report.get("page") or {}

    for e in entries:
        if e.get("evaluation") == "counted_by_playwright":
            said.append("%s is written in Playwright's dialect (%s), so it was "
                        "counted through the locator rather than inside the "
                        "page. It matched %s and %s of those were on screen."
                        % (e.get("name"), e.get("syntax"), e.get("matched"),
                           e.get("visible")))
        elif e.get("evaluation") == "playwright_only_syntax":
            said.append("%s is written in Playwright's dialect (%s). That is "
                        "valid for page.locator and a syntax error inside the "
                        "page, so it matches nothing there and says nothing "
                        "about it." % (e.get("name"), e.get("syntax")))
        elif e.get("evaluation") == "invalid_css_selector":
            said.append("%s is not a selector the browser accepts."
                        % e.get("name"))

    checked = [e for e in entries if "matched" in e]
    if checked and all(e.get("visible") == 0 for e in checked):
        if page.get("anything_visible") is False:
            said.append("Nothing on the page was visible at all, so "
                        "something hid it and did not put it back. On a run "
                        "that saves more than one document, look at what the "
                        "one before it left behind.")
        else:
            said.append("Every selector this app uses matched nothing that "
                        "was on screen.")
    for e in checked:
        if e.get("matched") and not e.get("visible"):
            words, roles = set(), set()
            for n in e.get("nodes") or []:
                words.update(n.get("signal_classes") or [])
                if n.get("role"):
                    roles.add(n["role"])
            # Only when the thing found looks like a dialog. An input of
            # type hidden matching nothing visible is an input of type
            # hidden, and saying otherwise every time is how a file stops
            # being read.
            dialogish = ({"modal", "dialog", "popup", "popover", "drawer",
                          "overlay", "lightbox"} & words) or ("dialog" in roles)
            if dialogish:
                said.append("%s matched %d node(s) and none of them were on "
                            "screen, and what it found is a %s. A framework "
                            "that leaves a hidden copy of a dialog in the "
                            "markup looks exactly like this."
                            % (e.get("name"), e["matched"],
                               ".".join(sorted(words)[:4]) or "dialog"))
            else:
                said.append("%s matched %d node(s) and none of them were on "
                            "screen." % (e.get("name"), e["matched"]))
        elif e.get("matched") == 0:
            said.append("%s matched nothing. Either the page had not drawn "
                        "yet or the selector is wrong." % e.get("name"))
    return said


def _tab_said(report: dict) -> list:
    if (report.get("extra") or {}).get("tab_off_the_providers_site") is True:
        return ["The open tab was not at an address this app reads, so the "
                "page was not read and nothing here is from it."]
    return []


def _page_said(report: dict) -> list:
    said = []
    page = report.get("page") or {}
    counts = page.get("counts") or {}
    if counts.get("passwords"):
        said.append("There is a password field on the page, so the session "
                    "probably ended.")
    named = counts.get("statements_and_documents_controls") or 0
    if named and not counts.get("statements_and_documents_shown"):
        said.append("A control named Statements and Documents is on the page "
                    "and does not show, as one behind a closed menu would not.")
    if "hidden" in (page.get("body_overflow"), page.get("html_overflow")):
        said.append("Scrolling is locked on the page, which is what an open "
                    "dialog does, and what makes a rendered document come "
                    "out as one blank screen.")
    return said


def _kept_said(report: dict) -> list:
    extra = report.get("extra") or {}
    kept = (extra.get("postmortem") or {}).get("kept") or {}
    if kept.get("box") == [0, 0]:
        return ["The block it kept measured nought by nought, so it "
                "rendered nothing."]
    return []


def _parser_said(report: dict) -> list:
    parser = (report.get("extra") or {}).get("parser") or {}
    if parser.get("candidates") and not parser.get("accepted"):
        why = parser.get("rejected") or {}
        top = max(why, key=why.get) if why else ""
        return ["%d line(s) looked like items and none were accepted%s."
                % (parser["candidates"],
                   ", all of them for %s" % top.replace("_", " ") if top else "")]
    return []


SURVEY_NOTE = (
    "Written because you asked for a survey with Diagnose. It holds counts "
    "and states and no text from the page, so there is nothing in it from "
    "your account. This is the file to attach to an issue. The detailed "
    "file Diagnose writes beside it keeps a word only when it is on "
    "PaperPull's fixed list and writes any other as its shape, so it can go "
    "with it. A screenshot, where Diagnose takes one, shows the page as it "
    "is and stays on this machine.")


# What a file says in place of a read of a tab that was not made. Ours, so
# it is written as it is. The key is the one words.write_shaped knows a
# Diagnose that read nothing by.
TAB_NOT_READ = Fixed("the tab was not at an address this app reads")
NOT_READ_KEY = "tab_not_read"


def _on_provider(page, allowed) -> bool:
    """Whether a tab shows an address the app reads. One that cannot be
    told is not, a tab with no check to ask among them."""
    try:
        return bool(allowed(page.url or ""))
    except Exception:
        return False


def read_tab(page, selectors, allowed) -> Optional[PageFacts]:
    """The page and its selectors as page_facts() reads them, or None for a
    tab that is not at an address `allowed` passes, which is not read. Asked
    before the read and again after it, since a tab can leave while it is
    read, and what was read of a tab that left is not kept."""
    if not _on_provider(page, allowed):
        return None
    try:
        facts = page_facts(page, selectors)
    except Exception:
        facts = PageFacts()
    return facts if _on_provider(page, allowed) else None


def _tab_not_read(extra) -> dict:
    """A file's extra, saying its tab was not read and why. The first key
    is the survey's own (#431), kept under its older name."""
    extra = dict(extra) if isinstance(extra, dict) else {}
    extra[Fixed("tab_off_the_providers_site")] = True
    extra[Fixed("page_not_read")] = TAB_NOT_READ
    return extra


def write_survey(diagnostics_dir, page=None, selectors=None, provider="",
                 journal=None, requests=None, identity=None, extra=None,
                 say=print, stopped=None, is_safe_url=None,
                 **ignored) -> Optional[str]:
    """The same survey as a failure file, asked for on purpose.

    Diagnose already wrote a second file next to this one, the detailed
    one a repair is read from, with the page's title, its address, the
    rows it found and the labels of its controls. That file was meant to
    stay on the tester's machine, and eighteen apps told the tester to
    attach it anyway, with whatever words a page's rows hold, an address
    or a vehicle among them. So it is built from the fixed word list now
    too, every word off the list written as its shape, and either can be
    sent.

    A screenshot, which half the apps take, is a picture of the page and
    cannot be built from a list, so it is the one thing that stays.

    `stopped` is the pressing.Stop Diagnose stopped at, a page it could
    not open say, and the survey is then of the page the window showed,
    with the stop's own step, reason and facts under "stopped", words the
    app wrote in its source and counts (#27).

    A tab at an address the check refuses is not read by the survey (#431),
    which says so instead. The check is `is_safe_url`, or the one its
    `requests` was made with, and with neither the page is not read. An app
    whose `requests` check covers only some of its pages, as a list of the
    addresses it may ask for does, passes `is_safe_url`.

    An app's detailed file and its picture of the page are made by its own
    Diagnose, which asks the same check through tabs.TabReads (#453).
    """
    facts = None
    if page is not None:
        # Asked before the read and again after it (read_tab).
        facts = read_tab(page, selectors,
                         is_safe_url or getattr(requests, "_is_safe", None))
        if facts is None:
            extra = _tab_not_read(extra)
            say("")
            say("  Diagnose's survey did not read the open tab, because it is not")
            say("  at an address this app reads. If it shows a sign-in page, sign")
            say("  in, then go to the provider's page and run Diagnose again.")
    if stopped is not None:
        extra = dict(extra or {})
        extra.pop("stopped", None)
        extra[Fixed("stopped")] = _fixed_fields(step=getattr(stopped, "step", ""),
                                               reason=getattr(stopped, "reason", ""),
                                               facts=dict(getattr(stopped, "facts", None) or {}))

    def told(out):
        return ("  Diagnose wrote a survey that is safe to send:",
                report_path_line(out),
                "  It holds counts and states and no text from your account.",
                "  Read it through, then attach it to this provider's issue.",
                "  The detailed file beside it can go with it. A screenshot,",
                "  where Diagnose takes one, stays on this machine.")

    out = write_failure(
        diagnostics_dir, command="diagnose", step="survey the page",
        reason="", page_facts=facts, provider=provider,
        journal=journal, requests=requests, extra=extra, say=say,
        kind="paperpull-survey", stem="survey", note=SURVEY_NOTE, told=told)
    from .words import read_nothing_in
    if read_nothing_in(diagnostics_dir):
        raise nothing_read()
    return out
