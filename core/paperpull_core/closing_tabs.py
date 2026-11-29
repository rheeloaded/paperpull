"""Closing a tab the run opened, without ever waiting on it for good (#221).

A press that brings a document can open tabs of its own, a viewer, a
popup, a page on the way to a download, and every app closes them once the
document is in. Each did it with Playwright's Page.close(), which has no
time limit and returns only once the browser says the tab is gone. On
0.71.0 a Wells Fargo run had its statement saved in its folder and then sat
for minutes, and its record of the document was never written. Between the
file landing and that record, the close of the tabs the press opened was
the one step that could wait without end.

So a tab is closed here. The browser is asked to close it the way
Playwright itself asks (Target.closeTarget, which runs no beforeunload
handler and so raises no "Leave site?" dialog), and the answer to that ask
comes at once whether or not the tab has gone. The tabs one call closes then
share one wait of at most WAIT_S seconds, which ends as soon as they are
gone. A tab still open after it is left open, and the log says so, with no
address, title or words of its page. Measured on 2026-11-24 in Playwright's
own Chromium attached over CDP, the ask answered in 0.05 s and the tab was
gone 0.1 s later, a page with a beforeunload handler too.

The browser's only tab is never closed, since closing it can close the
window the person was told to keep open (as tabs._close_if_blank). A tab
already closed is passed over. Nothing on any page is read, pressed, typed
or loaded.

A tab left open after the wait is in the browser's list of tabs when the
next press begins, so a later capture, which looks only at tabs its own
press opened, never takes it for its document.
"""
from __future__ import annotations

import logging
import time

log = logging.getLogger("paperpull.tabs")

# The longest the tabs one call closes are waited for, all together.
WAIT_S = 5.0
# How often they are looked at while waited for.
_LOOK_MS = 100


def _closed(tab) -> bool:
    try:
        return bool(tab.is_closed())
    except Exception:
        # A tab that cannot be asked belongs to a connection that has gone.
        return True


def _open_tabs(tab) -> list:
    try:
        return [t for t in tab.context.pages if not _closed(t)]
    except Exception:
        return []


def _ask_to_close(tab) -> bool:
    """The browser asked to close `tab`, without waiting for it to go.
    False when it could not be asked."""
    session = tab.context.new_cdp_session(tab)
    try:
        target = session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
        session.send("Target.closeTarget", {"targetId": target})
        return True
    finally:
        try:
            session.detach()
        except Exception:
            pass


def _pause(tabs, ms: int) -> None:
    """A short pause that lets Playwright hear what the browser said, taken on
    a tab that is still open, or a plain sleep when none is."""
    for tab in tabs:
        if _closed(tab):
            continue
        try:
            tab.wait_for_timeout(ms)
            return
        except Exception:
            continue
    time.sleep(ms / 1000.0)


def close_tabs(tabs, seconds: float = WAIT_S) -> list:
    """Close each of `tabs` and wait at most `seconds`, all together, for
    them to go. Returns the tabs still open after that, which are left
    open and said in the log. Never raises."""
    asked = []
    for tab in [t for t in (tabs or []) if t is not None]:
        if _closed(tab) or tab in asked:
            continue
        if len(_open_tabs(tab)) <= 1:
            log.info("the browser's only tab was left open rather than closed")
            continue
        try:
            if _ask_to_close(tab):
                asked.append(tab)
        except Exception as e:
            # The error's words can name the tab's address, so only its kind.
            log.info("a tab could not be asked to close: %s", type(e).__name__)
    if not asked:
        return []
    deadline = time.monotonic() + max(0.0, seconds)
    # Something to pause on that is not being closed, the run's own tab.
    others = [t for t in _open_tabs(asked[0]) if t not in asked]
    while any(not _closed(t) for t in asked) and time.monotonic() < deadline:
        _pause(others + asked, _LOOK_MS)
    left = [t for t in asked if not _closed(t)]
    if left:
        log.info("%d tab(s) the run opened were still open %g s after they were asked "
                 "to close, so they were left open and the run went on", len(left), seconds)
    return left


def close_tab(tab, seconds: float = WAIT_S) -> bool:
    """close_tabs for one tab. True when it is gone."""
    return not close_tabs([tab], seconds)
