"""What the app did, and what the page did about it.

The failure file says what the page looked like when a run gave up. It
cannot say anything about the state a run never reached, and that is
what makes a new provider expensive. Costco's bugs were stacked, so the
sixth was invisible until the fifth was fixed, and each layer cost a
round.

This is the layer above. A bounded record of every step the app took and
the state the page was in before and after, kept as it goes, so one
failure carries the evidence for several defects at once.

WHAT AN ENTRY IS

Four kinds, and nothing else.

    an operation    the app was about to do something it named
    a choice        it found N candidates and took the nth of them
    a checkpoint    the page's state at a transition, before and after
    a wait          which of several ways of waiting got the page ready,
                    written by paperpull_core.ready

A choice is the one that matters most and is the cheapest to get wrong.
Counting one collection and acting on the nth of another is a bug that
reads, from outside, exactly like a page that did not load. Recording
which collection each count came from puts the two numbers side by side
where a person can see they disagree.

WHAT A CHECKPOINT MAY SAY

The same rules as the failure file, because it ends up in the same file.
Counts, booleans, enums, durations, and words the app wrote in its own
source. No text, no attribute, no URL.

A checkpoint reads the page only while its tab shows an address the app
reads (#453), by the check the journal was made with, asked before the
read and again after it. Of any other tab it says only that it was not
read and why, and how the address changed, which is how a reader sees the
tab left. A journal made with no check reads no page.

A route change is the exception worth explaining. Whether an address
changed, and in which part, is the difference between a page that
reloaded and one that did not, and that was a bug on its own. So the
journal keeps the last address to compare against and never writes it
down. What comes out is one of "same", "hash", "query", "path", "host".

NOTHING HERE MAY RAISE

It runs during an ordinary run, including a run that is going fine. A
journal that throws turns a working provider into a broken one, so every
call is wrapped and every failure to record is silent.
"""
from __future__ import annotations

import time
from typing import Optional

from .failure import (TAB_NOT_READ, _count, _enum, _on_provider, _only_safe,
                      _step, error_kind)
from .words import Fixed, _fixed_fields

# A run that saves two hundred documents does not need two hundred
# thousand entries, and a file nobody can open helps nobody. The oldest
# go first, because the question is almost always what happened last.
MAX_ENTRIES = 300

# How many of an app's selectors a checkpoint counts. They come back in
# one round trip whatever the number, and a file listing forty of them
# at every transition is a file nobody reads.
MAX_WATCHED = 12

# What a step was for, from a fixed list, so a phase cannot become a
# sentence off a page.
PHASES = frozenset("""
start sign_in open_list switch_tab choose_range read_rows
open_item render_item finish_item close_item next_item
parse download verify done
""".split())

# How an address changed between two checkpoints. The whole point of
# keeping the address is to be able to say this and not write it down.
ROUTE_CHANGES = ("same", "hash", "query", "path", "host", "unknown")

_WATCH_JS = r"""
(selectors) => {
  const onScreen = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return false;
    const s = getComputedStyle(el);
    return s.display !== 'none' && s.visibility !== 'hidden' && s.opacity !== '0';
  };
  const out = {};
  for (const [name, sel] of selectors) {
    try {
      const found = document.querySelectorAll(sel);
      let visible = 0;
      for (const el of found) if (onScreen(el)) visible += 1;
      out[name] = [found.length, visible];
    } catch (e) {
      out[name] = null;
    }
  }
  const b = document.body;
  out['__page'] = [
    getComputedStyle(document.documentElement).overflow,
    b ? getComputedStyle(b).overflow : '',
    b ? b.scrollHeight : 0,
    document.readyState
  ];
  return out;
}
"""

_OVERFLOW = frozenset(("visible", "hidden", "scroll", "auto", "clip"))
_READY = frozenset(("loading", "interactive", "complete"))


def _route_change(before: str, after: str) -> str:
    """How an address changed, without either of them coming out."""
    if not before or not after:
        return "unknown"
    if before == after:
        return "same"
    from urllib.parse import urlsplit
    try:
        a, b = urlsplit(before), urlsplit(after)
    except ValueError:
        return "unknown"
    if a.hostname != b.hostname:
        return "host"
    if a.path != b.path:
        return "path"
    if a.query != b.query:
        return "query"
    if a.fragment != b.fragment:
        return "hash"
    return "same"


class Journal:
    """A bounded record of what a run did, kept as it goes.

    `watch` names the entries of the app's own FALLBACK table to count
    at every checkpoint. Left empty it counts all of them, up to a cap,
    which is what every app does, because choosing per app is a decision
    nobody has the knowledge to make before the first failure and the
    cost of counting eight selectors is one round trip either way."""

    def __init__(self, page=None, selectors: Optional[dict] = None,
                 watch=(), limit: int = MAX_ENTRIES, is_safe_url=None):
        self.entries: list = []
        self.dropped = 0
        self.limit = max(10, int(limit))
        self._page = page
        self._allowed = is_safe_url
        self._started = time.time()
        self._last_url = ""
        self._pairs = []
        if isinstance(selectors, dict):
            from .failure import playwright_only
            names = list(watch) or list(selectors)
            for name in names[:MAX_WATCHED]:
                sel = selectors.get(name)
                # One in Playwright's dialect is a syntax error inside
                # the page, so it is left out rather than asked about.
                if sel and not playwright_only(str(sel)):
                    self._pairs.append([str(name)[:40], str(sel)])

    # -- writing -----------------------------------------------------------

    def _add(self, entry: dict) -> None:
        # An entry's kind is the code's own word, read back by name.
        entry["kind"] = Fixed(entry["kind"])
        entry["at_ms"] = _count((time.time() - self._started) * 1000)
        entry["i"] = len(self.entries) + self.dropped
        self.entries.append(_fixed_fields(**entry))
        while len(self.entries) > self.limit:
            self.entries.pop(0)
            self.dropped += 1

    def op(self, phase: str, operation: str, ordinal=None, **facts) -> None:
        """The app is about to do something it named.

        `operation` is a word from the source, "open the receipt". Facts
        are counts and words from the source, and anything else is
        dropped rather than written."""
        try:
            entry = {"kind": "op",
                     "phase": _enum(phase, PHASES, "other"),
                     "operation": _step(operation)}
            if ordinal is not None:
                entry["ordinal"] = _count(ordinal)
            if facts:
                entry["facts"] = _only_safe(facts)
            self._add(entry)
        except Exception:
            pass

    def chose(self, selector_id: str, collection: str, candidates: int,
              ordinal: int, precondition: str = "") -> None:
        """It found N candidates in a named collection and took the nth.

        The collection is the part that matters. Counting the rows and
        then acting on the nth button is a bug that reads from outside
        exactly like a page that did not load, and two entries naming
        different collections with different counts is that bug on the
        page in front of you."""
        try:
            self._add({
                "kind": "chose",
                "selector_id": _step(selector_id) if " " in str(selector_id)
                else str(selector_id)[:40],
                "collection": _step(collection),
                "candidates": _count(candidates),
                "ordinal": _count(ordinal),
                "precondition": _enum(precondition,
                                      ("visible", "attached", "enabled",
                                       "none"), "none"),
            })
        except Exception:
            pass

    def result(self, outcome: str, error=None, **facts) -> None:
        """How the last thing turned out, as a word from the source."""
        try:
            entry = {"kind": "result", "outcome": _step(outcome)}
            if error is not None:
                entry["error"] = error_kind(error)
            if facts:
                entry["facts"] = _only_safe(facts)
            self._add(entry)
        except Exception:
            pass

    def waited(self, name: str, readiness) -> None:
        """Which of the maintainer's guesses at a wait got the page ready.

        Written by paperpull_core.ready. Strategy names and outcomes come
        from its fixed lists and anything else is written as "other", so
        the only free word is the wait's own name from the source."""
        try:
            from .ready import OUTCOMES, STRATEGIES
            attempts = []
            for a in list(getattr(readiness, "attempts", ()))[:12]:
                attempts.append(_fixed_fields(
                    strategy=_enum(getattr(a, "strategy", ""), STRATEGIES),
                    outcome=_enum(getattr(a, "outcome", ""), OUTCOMES),
                    ms=_count(getattr(a, "ms", 0)),
                ))
            winner = getattr(readiness, "winner", "")
            self._add({
                "kind": "waited",
                "name": _step(name),
                "ready": bool(getattr(readiness, "ready", False)),
                "winner": _enum(winner, STRATEGIES, "none"),
                "elapsed_ms": _count(getattr(readiness, "elapsed_ms", 0)),
                "attempts": attempts,
            })
        except Exception:
            pass

    def checkpoint(self, name: str, page=None) -> dict:
        """The page's state at a transition.

        One round trip. Counts for each watched selector, whether the
        page is locked, and how the address changed since the last one.

        A tab that is not at an address the app reads is not asked, and
        the entry says so in place of the counts."""
        entry = {"kind": "checkpoint", "name": _step(name)}
        page = page or self._page
        read = not page or _on_provider(page, self._allowed)
        try:
            raw = page.evaluate(_WATCH_JS, self._pairs) if page and read else {}
        except Exception as e:
            entry["evaluation"] = error_kind(e)
            self._add(entry)
            return entry
        # Asked again afterwards, since a tab can leave while it is read.
        if not (read and (not page or _on_provider(page, self._allowed))):
            entry["not_read"] = TAB_NOT_READ
        elif isinstance(raw, dict):
            counts = {}
            # Keyed by the names this side asked about, never by whatever
            # keys came back, since any script on the page can add some.
            for name, _sel in self._pairs:
                value = raw.get(name)
                if isinstance(value, list) and len(value) == 2:
                    counts[name] = _fixed_fields(matched=_count(value[0]), visible=_count(value[1]))
                else:
                    counts[name] = None
            entry["watching"] = counts
            page_bits = raw.get("__page")
            if isinstance(page_bits, list) and len(page_bits) == 4:
                entry["html_overflow"] = _enum(page_bits[0], _OVERFLOW)
                entry["body_overflow"] = _enum(page_bits[1], _OVERFLOW)
                entry["body_scroll_height"] = _count(page_bits[2])
                entry["ready"] = _enum(page_bits[3], _READY)
        try:
            url = page.url or "" if page else ""
        except Exception:
            url = ""
        entry["route_change"] = Fixed(_route_change(self._last_url, url))
        self._last_url = url
        self._add(entry)
        return entry

    # -- reading -----------------------------------------------------------

    def report(self) -> dict:
        """The journal as it goes into a failure file."""
        return _fixed_fields(entries=list(self.entries), dropped_oldest=self.dropped,
                             limit=self.limit)


def summarize(journal: dict) -> list:
    """What a reader should notice, in sentences.

    Read from the journal alone, because the point of keeping one is to
    say something about the layers a run got past before it stopped."""
    said = []
    if not isinstance(journal, dict):
        return said
    entries = [e for e in (journal.get("entries") or []) if isinstance(e, dict)]
    if not entries:
        # No journal is not a finding. An app that does not keep one
        # should not have sentences written about it.
        return said

    # Two collections counted differently, which is the bug that reads
    # like a page that did not load.
    chosen = [e for e in entries if e.get("kind") == "chose"]
    by_selector: dict = {}
    for e in chosen:
        by_selector.setdefault(e.get("selector_id"), set()).add(
            (e.get("collection"), e.get("candidates")))
    for selector, seen in by_selector.items():
        collections = {c for c, _ in seen}
        if len(collections) > 1:
            counts = ", ".join("%s had %s" % (c, n) for c, n in sorted(seen))
            said.append("%s was chosen from more than one collection in the "
                        "same run (%s). Counting one and acting on another is "
                        "a bug that looks from outside like a page that did "
                        "not load." % (selector, counts))
    for e in chosen:
        if e.get("candidates") and e.get("ordinal", 0) >= e["candidates"]:
            said.append("%s took item %d of %d, which is past the end."
                        % (e.get("selector_id"), e["ordinal"], e["candidates"]))

    checks = [e for e in entries if e.get("kind") == "checkpoint"]
    for e in checks:
        if e.get("not_read"):
            said.append("At \"%s\" the tab was not at an address this app "
                        "reads, so the page was not read." % e.get("name"))
            break
    for e in checks:
        if e.get("route_change") == "hash":
            said.append("At \"%s\" only the part after the # changed, so the "
                        "browser loaded nothing. A page that has to be fresh "
                        "has to be asked for." % e.get("name"))
    # A list that was there and then was not.
    for before, after in zip(checks, checks[1:]):
        for name, was in (before.get("watching") or {}).items():
            now = (after.get("watching") or {}).get(name)
            if not isinstance(was, dict) or not isinstance(now, dict):
                continue
            if was.get("visible") and not now.get("visible") and now.get("matched"):
                said.append("Between \"%s\" and \"%s\" the %s stopped being "
                            "visible while still being there. Something hid "
                            "it and did not put it back."
                            % (before.get("name"), after.get("name"), name))
    for e in checks:
        if e.get("body_overflow") == "hidden" or e.get("html_overflow") == "hidden":
            said.append("At \"%s\" scrolling was locked, which is what an "
                        "open dialog does and what makes a rendered document "
                        "come out as one blank screen." % e.get("name"))
            break

    # Which wait each page needed, once per wait. This is what the next
    # round hard-codes, so it is said even when the run went fine.
    # One sentence a wait, from the entry that matters. A wait that never
    # came is what stopped the run, so it wins over an earlier one that
    # was ready at once. Reading the first entry said "was ready before
    # anything waited" about the wait that had just failed.
    chosen: dict = {}
    for e in entries:
        if e.get("kind") != "waited":
            continue
        held = chosen.get(e.get("name"))
        # the first failure is kept, otherwise the latest answer
        if held is None or held.get("ready"):
            chosen[e.get("name")] = e
    for e in chosen.values():
        tried = ", ".join(a.get("strategy", "other")
                          for a in e.get("attempts") or []
                          if a.get("strategy") != "already") or "nothing"
        if not e.get("ready"):
            said.append("\"%s\" never became ready. Tried %s, for %d ms in "
                        "all." % (e.get("name"), tried,
                                  e.get("elapsed_ms", 0)))
        elif e.get("winner") == "already":
            said.append("\"%s\" was ready before anything waited."
                        % e.get("name"))
        elif e.get("winner") == "late":
            said.append("\"%s\" came right only after every wait had "
                        "finished without it (%s). None of them is the "
                        "right one." % (e.get("name"), tried))
        elif (e.get("attempts") or [{}])[-1].get("outcome") == \
                "satisfied_while_waiting":
            # It came right while this wait was still waiting for its own
            # condition, so that condition is not the answer either.
            said.append("\"%s\" was ready while waiting on %s, in %d ms, "
                        "before that wait's own sign came. Tried %s."
                        % (e.get("name"), e.get("winner"),
                           e.get("elapsed_ms", 0), tried))
        else:
            said.append("\"%s\" was ready after %s, in %d ms. Tried %s."
                        % (e.get("name"), e.get("winner"),
                           e.get("elapsed_ms", 0), tried))

    if not any(e.get("phase") == "next_item" for e in entries
               if e.get("kind") == "op"):
        said.append("No second document was attempted, so nothing here says "
                    "whether this provider works more than once.")
    return said[:20]
