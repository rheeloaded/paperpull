"""The tab a run works in is on the provider's own site or one of the run's
own, and never a tab of another site.

A run attaches to the browser login.bat left open, the person's own, with
whatever tabs they have in it. Most document apps took a tab on the
provider's site when one was open and otherwise the first open tab of any
site at all, and Resume goes straight to the documents, so nothing opened
the provider's page first. With the tab the person signed in with closed,
AAFMAA clicked a link named "1" on whatever page that tab showed and read
its rows, American Express and Navy Federal clicked links named like their
own menus there, and Ally and Chase pressed a documents control on it and
then loaded their own addresses into it, as TSP did. Every document was
then marked for manual review, or the run said the session had expired,
and each app had read the other site's page for a sign-in or a check first.
Golden 1 did the same through a helper of its own, and Target always took
the browser's first tab.

So every app answers two questions the same way, here.

  * Which tab. The person's tab on the provider's own site when one is open,
    and otherwise a new tab of the run's own (new_tab), never one of another
    site. Of several of theirs, one that does not look signed out, then the
    most recently used (pick).
  * Whether the tab is still on the site before each document (on_its_site).
    A tab of the person's that has left the site is theirs and is let go of,
    never loaded or read. A provider that keeps its session in the tab the
    person signed in with cannot be reached from a new tab, so the run stops
    at that document and says so, leaving it and the rest for the next run.
    Any other provider's documents page is opened in a tab of the run's own,
    the way discovery opens it.

Diagnose asks a third, of the tab it already has. Whether it shows an
address the app reads, before its detailed file and its screenshot are made
of it and again after (TabReads, #453).
"""
from __future__ import annotations

import json
import time
import weakref
from .closing_tabs import close_tab, close_target
from .failure import NOT_READ_KEY, TAB_NOT_READ, _on_provider
from .words import Fixed

# The tabs this run opened. Only these may be loaded somewhere new when they
# are not on the provider's site. Weak, so a closed tab is not kept alive.
_OWN = weakref.WeakSet()

# How many times, a tenth of a second apart, a tab made behind is looked for
# among the context's tabs before it is closed and a new page used instead.
_BEHIND_LOOKS = 40


def new_tab(context, background=False):
    """A new tab in the signed-in context, known from then on as one this
    run opened rather than one of the person's.

    With `background` the tab is made behind the person's tab, so the
    browser does not come to the front of their screen, which Playwright's
    new_page always does. Chromium makes it over the DevTools protocol
    (Target.createTarget with background), asked only of an attached browser
    whose one context is this one. A browser that will not make it, or a tab
    that never shows among the context's tabs, gives a new page as without
    `background`, the tab it made closed first. Without `background` nothing
    is asked of the browser but new_page, as before."""
    tab = _behind(context) if background else None
    if tab is None:
        tab = context.new_page()
    try:
        _OWN.add(tab)
    except TypeError:
        pass
    return tab


def _behind(context):
    """A blank tab made behind the person's, or None when it cannot be."""
    try:
        browser = getattr(context, "browser", None)
        if browser is None or len(browser.contexts) != 1 or browser.contexts[0] is not context:
            return None
        session = browser.new_browser_cdp_session()
    except Exception:
        return None
    target = None
    try:
        made = session.send("Target.createTarget", {"url": "about:blank", "background": True})
        target = made.get("targetId") if isinstance(made, dict) else None
        if not target:
            return None
        for _ in range(_BEHIND_LOOKS):
            # Reading each tab's id is a request to the browser, which also
            # lets Playwright hear of the new tab.
            tab = next((t for t in list(context.pages) if _target_id(context, t) == target), None)
            if tab is not None:
                return tab
            time.sleep(0.1)
        close_target(session, target)
        return None
    except Exception:
        # A tab made before the error is closed, so none is left behind.
        if target:
            close_target(session, target)
        return None
    finally:
        try:
            session.detach()
        except Exception:
            pass


def _target_id(context, tab) -> str:
    """The browser's id of a tab, "" when it cannot be read. Reads nothing
    of the tab's page."""
    session = None
    try:
        session = context.new_cdp_session(tab)
        return session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
    except Exception:
        return ""
    finally:
        if session is not None:
            try:
                session.detach()
            except Exception:
                pass


def pick(context, theirs, looks_signed_out=None, cdp_url=None):
    """The tab a run works in, among the person's tabs on the provider's own
    site, or a new tab of the run's own when none of them is open.

    `theirs` is the app's own list of the person's tabs, already let
    through by its own test of an address, and nothing else is ever looked
    at. Of those, one that does not look signed out is taken, the most
    recently used such, then the most recently used of them all, since that
    is where the person signs in again.

    Most recently used is the browser's own word for it. An attach lists
    its tabs in no order at all, measured over a real attach, while the
    browser's debugging address at `cdp_url` lists them by when each was
    last used, the most recent first. So with `cdp_url` given the tabs are
    put in that order, each known there by the id the browser gave it. A
    tab that list does not name, one opened after it was read, counts as
    the most recently used. When the list cannot be read at all the order
    the attach gave is kept and the signed-out check alone tells the tabs
    apart.

    Taking the oldest is what said Ally had signed a person out every time
    on PaperPull Server (#272). The browser there brings back the tab of an
    old session first, dead and showing Ally's sign-in, and each Open
    sign-in window opens another tab after it. The person signed in in the
    most recently used and the run read the oldest.

    `looks_signed_out(tab)` is the app's own check, asked only when there
    is more than one tab to choose from, so a single tab is taken as
    before without anything read from it. A check that cannot answer is
    taken as one that does not know the tab is signed in. A tab that is
    closed, or whose address cannot be read, is passed over. Nothing is done
    to any tab while choosing, no tab is loaded, pressed or closed."""
    open_tabs = []
    for tab in list(theirs or ()):
        try:
            if tab is None or tab.is_closed():
                continue
            tab.url
        except Exception:
            continue
        open_tabs.append(tab)
    if not open_tabs:
        return new_tab(context)
    if len(open_tabs) > 1:
        open_tabs = _oldest_first(context, open_tabs, cdp_url)
    if looks_signed_out is not None and len(open_tabs) > 1:
        for tab in reversed(open_tabs):
            try:
                if not looks_signed_out(tab):
                    return tab
            except Exception:
                continue
    return open_tabs[-1]


def _oldest_first(context, open_tabs, cdp_url):
    """These tabs, the least recently used first, by the browser's own list
    of its tabs at its debugging address, or as they were given when that
    list cannot be read. A tab the list does not name is taken as the most
    recently used. Reading the list and each tab's id does nothing to a
    tab."""
    if not cdp_url or not str(cdp_url).startswith(("http://", "https://")):
        return open_tabs
    try:
        from .browser import open_local
        from .characters import whole_json
        with open_local(str(cdp_url).rstrip("/") + "/json/list", timeout=5) as answer:
            listed = [t.get("id") for t in whole_json(json.loads(answer.read().decode("utf-8")))
                      if isinstance(t, dict) and t.get("type") == "page"]
    except Exception:
        return open_tabs
    place = []
    for tab in open_tabs:
        try:
            session = context.new_cdp_session(tab)
            try:
                found = session.send("Target.getTargetInfo")["targetInfo"]["targetId"]
            finally:
                try:
                    session.detach()
                except Exception:
                    pass
        except Exception:
            return open_tabs
        # The list names the most recently used first, and a tab it does
        # not name was opened after it was read.
        place.append(listed.index(found) if found in listed else -1)
    order = sorted(range(len(open_tabs)), key=lambda i: place[i], reverse=True)
    return [open_tabs[i] for i in order]


def is_own(tab) -> bool:
    """Whether this run opened the tab (new_tab)."""
    try:
        return tab in _OWN
    except TypeError:
        return False


def on_site(tab, on_its_host) -> bool:
    """Whether the tab is open and on the provider's own site, by the same
    test of an address the app picks the person's tab with. Never True for a
    closed tab or one whose address cannot be read."""
    try:
        if tab is None or tab.is_closed():
            return False
        return bool(on_its_host(tab.url or ""))
    except Exception:
        return False


def on_its_site(app, on_its_host, provider: str, open_documents=None, ready=None):
    """The tab the next document is taken in, on the provider's own site.

    `app` is the run. Its page() hands over the tab it works in and its
    _work_page holds it. `on_its_host` says whether an address is the
    provider's own, and `provider` is the name the run says it by.

    The tab page() hands over is used while it is on the site. A tab of the
    person's that is not, moved somewhere else during the run, is theirs, so
    it is let go of and page() is asked again, for another of theirs on the
    site or a new tab of the run's own.

    `open_documents(tab)` opens the provider's documents page in a tab by
    its address, the way discovery does, and is given for a provider whose
    session is a cookie, which a new tab shares. `ready(tab)` is given when
    the documents need one page of the site, or something done there, and
    says the tab has it, and a tab on the site without it is sent there
    first. Without `open_documents` the provider keeps its session in the
    tab the person signed in with, which a tab of the run's own never has,
    even once something has loaded the site in it, so the run stops here
    and says so. It also stops when the page would not open on the site.
    Either way nothing is asked of the provider for this document, which is
    left as it was for the next run."""
    page = app.page()
    if not on_site(page, on_its_host) and not is_own(page):
        app._work_page = None
        page = app.page()
    there = on_site(page, on_its_host)
    if open_documents is None:
        if there and not is_own(page):
            return page
        _close_if_blank(page)
        stop(app, [
            "The %s tab you signed in with is not open." % provider,
            "%s keeps your session in that tab, and a new tab would not be "
            "signed in, so nothing was asked of %s." % (provider, provider),
            "Open %s with login.bat, sign in, keep the window open, and run "
            "this again." % provider,
        ])
    if there and (ready is None or ready(page)):
        return page
    open_documents(page)
    if on_site(page, on_its_host) and (ready is None or ready(page)):
        return page
    _close_if_blank(page)
    stop(app, [
        "Your %s documents page did not open, so nothing was asked of %s "
        "for this document." % (provider, provider),
        "Open %s with login.bat, sign in, keep the window open, and run "
        "this again." % provider,
    ])


def stop(app, lines) -> None:
    """Say why the run stops and stop it, as a stop. Leaving on SystemExit
    with the exception in flight is what the core reports as a run that
    stopped, never one that finished clean."""
    try:
        app.progress.save(backup=True)
    except Exception:
        pass
    print()
    for i, line in enumerate(lines):
        print(("!! " if i == 0 else "   ") + line)
    raise SystemExit(0)


def _close_if_blank(tab) -> None:
    """A tab this run opened that never left its blank page is closed rather
    than left behind, unless it is the browser's only tab, since closing that
    could close the window the person was told to keep open."""
    try:
        if not is_own(tab) or tab.is_closed() or (tab.url or "about:blank") != "about:blank":
            return
        if len([t for t in tab.context.pages if not t.is_closed()]) > 1:
            close_tab(tab)
    except Exception:
        pass


class TabNotRead(Exception):
    """Raised by TabReads to end Diagnose's look at a tab that is not at an
    address the app reads. An Exception, so the `except Exception` every
    Diagnose ends its look with catches it."""

    def __init__(self):
        super().__init__(str(TAB_NOT_READ))


class TabReads:
    """Diagnose's own look at a tab, for its detailed file and screenshot,
    made only while the tab shows an address the app reads (#453).

    The detailed file holds the tab's address, its title, its rows and the
    labels of its controls, and a screenshot is a picture of it. A tab that
    has landed somewhere else, a separate sign-on page say, was read all
    the same. So an app's Diagnose asks here, where every app's survey
    already does (#431).

        tab = tabs.TabReads(page, site.is_safe_url)
        ...
        tab.sure()              once the page is opened, before it is read
        if tab.reads(): ...     the same, where nothing catches an exception
        ...
        tab.screenshot(path)    in place of page.screenshot
        tab.keep(info)          before write_shaped(out, info, words)

    sure() raises TabNotRead for a tab at an address the check refuses, so
    nothing after it in the look is asked of that tab. screenshot() asks
    before and after the picture and keeps none of a tab that was not there
    both times. `shot` says whether it kept one. keep() asks again, since a tab can leave while it is read,
    and for a tab that was not at such an address, then or now, it leaves
    `info` saying that the tab was not read and why. What Diagnose gathered
    before its first check, which is nothing of the tab, stays. Once a
    check has passed, what was gathered may be of the tab that left, so
    only the time and the stop Diagnose made are kept.

    One of these is one look and one file. A Diagnose that writes a file
    for each of several pages makes one for each.

    The check is `is_safe_url`, or the one `requests` was made with, and
    with neither no tab is read, as in write_survey. A tab that leaves and
    comes back between two checks is not noticed.
    """

    def __init__(self, page=None, is_safe_url=None, requests=None, say=print):
        self._page = page
        self._allowed = is_safe_url or getattr(requests, "_is_safe", None)
        self._say = say
        # Whether a check has let this look read the tab, and whether the
        # look has found the tab somewhere the app does not read.
        self._passed = False
        self.skipped = False
        # Whether this look kept a picture, so nothing says there is one,
        # or none, when that is not so.
        self.shot = False

    def on_site(self, page=None) -> bool:
        """Whether the tab shows an address the app reads, now."""
        return _on_provider(self._page if page is None else page, self._allowed)

    def sure(self, page=None) -> None:
        """Asked before the tab is read. `page` is another tab this look
        reads, where an app's Diagnose reads more than one."""
        if not self.skipped and self.on_site(page):
            self._passed = True
            return
        self.skipped = True
        raise TabNotRead()

    def reads(self, page=None) -> bool:
        """sure(), as an answer, for a look with nothing around it to
        catch what sure() raises."""
        try:
            self.sure(page)
        except TabNotRead:
            return False
        return True

    def screenshot(self, path, page=None, **how) -> None:
        """A picture of the whole page at `path`, taken and kept only while
        the tab shows an address the app reads. `how` goes to the page's own
        screenshot in place of full_page=True."""
        self.sure(page)
        shot = (self._page if page is None else page).screenshot(**(how or {"full_page": True}))
        self.sure(page)
        from .shared_folder import write_bytes
        write_bytes(str(path), shot)
        self.shot = True

    def keep(self, found, page=None):
        """Asked of what a look gathered, before it is written. For a tab
        that was read and is still at an address the app reads, `found` is
        left as it is. For any other, `found` is left holding that the tab
        was not read and why, as described above, and that is said. Returns
        `found`, so one tab's part of a file made from two can be kept as
        it is made. write_shaped then ends such a Diagnose as one that read
        nothing useful (words.read_nothing_in)."""
        # With no tab at all there was nothing to read, and nothing to say
        # of one.
        none = self._page is None and page is None
        if not self.skipped and (none or self.on_site(page)):
            return found
        self.skipped = True
        kept = dict(found) if isinstance(found, dict) else {}
        if self._passed:
            kept = {k: kept[k] for k in ("timestamp", "stopped") if k in kept}
        elif "TabNotRead" in str(kept.get("error")) or str(TAB_NOT_READ) in str(kept.get("error")):
            # What the app's own handler made of sure()'s exception.
            del kept["error"]
        kept[Fixed(NOT_READ_KEY)] = True
        kept[Fixed("why")] = TAB_NOT_READ
        if isinstance(found, dict):
            found.clear()
            found.update(kept)
            kept = found
        try:
            self._say("")
            if self.shot:
                # The picture was taken between two checks that passed, so
                # it is of the provider's page, and it is still there.
                self._say("  Diagnose did not read the open tab for its detailed file,")
                self._say("  because the tab is not at an address this app reads. The")
                self._say("  screenshot beside it was taken while the tab still was.")
            else:
                self._say("  Diagnose did not read the open tab for its detailed file, and")
                self._say("  took no screenshot of it, because the tab is not at an address")
                self._say("  this app reads.")
        except Exception:
            pass
        return kept
