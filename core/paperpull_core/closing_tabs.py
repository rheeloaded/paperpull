"""Closing a tab the run opened, without waiting on the browser for good (#221).

A press that brings a document can open tabs of its own, a viewer, a
popup, a page on the way to a download, and every app closes them once the
document is in. Each did it with Playwright's Page.close(), which sends the
browser Target.closeTarget and then waits, with no time limit, until the
browser says the tab is gone. On 0.71.0 a Wells Fargo run had its statement
saved in its folder and then sat for minutes, and its record of the
document was never written. Between the file landing and that record, the
close of the tabs the press opened was the one step that could wait without
end.

So a tab is closed here. The browser is sent the same Target.closeTarget
Playwright sends, which runs no beforeunload handler and so raises no
"Leave site?" dialog. Chromium answers it as soon as it has asked the tab to
close, and that answer is all this waits for (measured on 2026-11-24 in
Playwright's own Chromium attached over CDP, the answer in 0.05 s and the
tab gone 0.1 s later, a page with a beforeunload handler too). The tabs one
call closes then share one wait of at most WAIT_S seconds, which ends as
soon as they are gone. A tab still open after it is left open, and the log
says how many, with no address, title or words of its page.

What this does not bound is the browser's answer to the ask itself, the
four requests that open a session on the tab, ask its id, ask the close and
let the session go. A browser that never answered those would still hold
the run, as it would hold any other request.

A tab is never closed when it is the only open tab of its context, since
closing it can close the window the person was told to keep open (as
tabs._close_if_blank). A tab already closed is passed over. A tab the
browser will not let this ask to close (a session that cannot be opened, a
browser that is not Chromium) is left open and said in the log, never closed
with Playwright's own close, whose wait has no end. The close was measured
in Playwright's own Chromium only, not in Edge or Chrome. Nothing on any
page is read, pressed, typed or loaded.
"""
from __future__ import annotations

import logging
import time

log = logging.getLogger("paperpull.tabs")

# The longest the tabs one call closes are waited for, all together.
WAIT_S = 5.0
# How often they are looked at while waited for.
_LOOK_MS = 100


def _is_a_page(tab) -> bool:
    """Whether `tab` is a Playwright tab, which only a browser can close."""
    try:
        from playwright.sync_api import Page
    except Exception:
        return False
    return isinstance(tab, Page)


def _closed(tab) -> bool:
    try:
        return bool(tab.is_closed())
    except Exception:
        # A tab that cannot be asked belongs to a connection that has gone.
        return True


def _others(tab) -> list:
    """The context's other open tabs."""
    try:
        return [t for t in tab.context.pages if t is not tab and not _closed(t)]
    except Exception:
        return []


def _ask_to_close(tab) -> None:
    """The browser asked to close `tab`, without waiting for it to go. Raises
    when it could not be asked."""
    session = tab.context.new_cdp_session(tab)
    try:
        target = session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
        session.send("Target.closeTarget", {"targetId": target})
    finally:
        try:
            session.detach()
        except Exception:
            pass


def close_target(session, target_id: str) -> None:
    """Ask the browser, over a session already open on it, to close the tab
    it knows as `target_id`, one that has no Playwright tab to hand here
    (tabs.new_tab made it behind and the context never showed it). Waits for
    nothing and never raises."""
    try:
        session.send("Target.closeTarget", {"targetId": target_id})
    except Exception as e:
        log.info("a tab could not be asked to close (%s)", type(e).__name__)


def _pause(tabs, ms: int) -> None:
    """A short pause that lets Playwright hear what the browser said, taken on
    an open tab (a timer of the browser's, which reads and presses nothing),
    or a plain sleep when none is open."""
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
    them to go. Returns the tabs still open after that, the only tab of its
    context and any the browser could not be asked to close among them.
    Never raises."""
    handed, asked = [], []
    for tab in [t for t in (tabs or []) if t is not None]:
        if any(tab is h for h in handed):
            continue
        handed.append(tab)
        if not _is_a_page(tab):
            # Not a browser's tab at all, a stand-in a test made, so it is
            # closed by its own close(), which has no browser to wait on,
            # unless it says it is closed already.
            try:
                if not (hasattr(tab, "is_closed") and tab.is_closed() is True):
                    tab.close()
            except Exception as e:
                log.info("a tab could not be asked to close (%s)", type(e).__name__)
            continue
        if _closed(tab):
            continue
        if not _others(tab):
            log.info("the only open tab was left open rather than closed")
            continue
        try:
            _ask_to_close(tab)
            asked.append(tab)
        except Exception as e:
            # The error's words can name the tab's address, so only its kind.
            log.info("a tab could not be asked to close (%s)", type(e).__name__)
    if asked:
        deadline = time.monotonic() + max(0.0, seconds)
        while any(not _closed(t) for t in asked) and time.monotonic() < deadline:
            _pause(_others(asked[0]) + asked, _LOOK_MS)
        stuck = [t for t in asked if not _closed(t)]
        if stuck:
            log.info("%d tab(s) the run opened were still open %g s after they were asked "
                     "to close, so they were left open and the run went on", len(stuck), seconds)
    return [t for t in handed if _is_a_page(t) and not _closed(t)]


def close_tab(tab, seconds: float = WAIT_S) -> bool:
    """close_tabs for one tab. True when it is gone."""
    return not close_tabs([tab], seconds)
