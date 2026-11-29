"""The tab a run works in, and the check before each document (tabs.py).

Each rule is held here with a stand-in for a tab, which notes everything
done to it. The apps' own browser tests and the census in
test_no_app_acts_on_another_sites_tab.py hold the same rules in real
browsers and across every app.
"""
from urllib.parse import urlsplit

import pytest

from paperpull_core import tabs

SITE_HOST = "documents.provider.test"
ON_SITE = "https://%s/statements" % SITE_HOST
ELSEWHERE = "https://www.elsewhere.test/inbox"


def on_its_host(url):
    return urlsplit(url or "").hostname == SITE_HOST


class Tab:
    def __init__(self, url, context):
        self.url = url
        self.context = context
        self.closed = False
        self.done = []

    def is_closed(self):
        return self.closed

    def close(self):
        self.done.append("close")
        self.closed = True

    def goto(self, url, **_kw):
        self.done.append(("goto", url))
        self.url = url


class Context:
    def __init__(self):
        self.pages = []

    def new_page(self):
        tab = Tab("about:blank", self)
        self.pages.append(tab)
        return tab


class Run:
    """A run as tabs.on_its_site sees it, a page() that picks the person's
    tab on the site or opens one of its own, a _work_page, and progress."""

    def __init__(self, context):
        self.context = context
        self._work_page = None
        self.saved = []
        self.progress = self

    def save(self, backup=False):
        self.saved.append(backup)

    def page(self):
        if self._work_page is not None and not self._work_page.is_closed():
            return self._work_page
        theirs = [t for t in self.context.pages if tabs.on_site(t, on_its_host)]
        self._work_page = theirs[0] if theirs else tabs.new_tab(self.context)
        return self._work_page


def a_run(*urls):
    context = Context()
    for url in urls:
        context.pages.append(Tab(url, context))
    return Run(context), context


def test_a_tab_on_the_site_is_used_as_it_is():
    run, context = a_run(ELSEWHERE, ON_SITE)
    theirs = context.pages[1]
    assert tabs.on_its_site(run, on_its_host, "Provider") is theirs
    assert not theirs.done and not context.pages[0].done


def test_a_new_tab_is_the_runs_own_and_one_of_the_persons_is_not():
    run, context = a_run(ON_SITE)
    assert not tabs.is_own(context.pages[0])
    assert tabs.is_own(tabs.new_tab(context))


def test_with_no_tab_on_the_site_a_tab_session_provider_stops_and_says_so(capsys):
    run, context = a_run(ELSEWHERE)
    elsewhere = context.pages[0]
    with pytest.raises(SystemExit) as stopped:
        tabs.on_its_site(run, on_its_host, "Provider")
    out = capsys.readouterr().out
    assert stopped.value.code == 0
    assert "!! The Provider tab you signed in with is not open." in out
    assert "login.bat" in out
    assert not elsewhere.done, "the other site's tab was never touched"
    assert run.saved == [True], "progress is saved before the stop"
    own = [t for t in context.pages if tabs.is_own(t)]
    assert own and own[0].closed, "the blank tab the run opened is not left behind"


def test_the_runs_only_tab_is_not_closed_at_the_stop(capsys):
    """Closing the browser's only tab could close the window the person was
    told to keep open."""
    run, context = a_run()
    with pytest.raises(SystemExit):
        tabs.on_its_site(run, on_its_host, "Provider")
    assert len(context.pages) == 1 and not context.pages[0].closed


def test_with_no_tab_on_the_site_a_cookie_provider_opens_its_page_in_its_own_tab():
    run, context = a_run(ELSEWHERE)
    elsewhere = context.pages[0]
    opened = []

    def open_documents(tab):
        opened.append(tab)
        tab.goto(ON_SITE)

    got = tabs.on_its_site(run, on_its_host, "Provider", open_documents)
    assert tabs.is_own(got) and opened == [got] and got.url == ON_SITE
    assert not elsewhere.done


def test_the_persons_tab_that_left_the_site_is_let_go_and_never_touched(capsys):
    """Moved somewhere else during the run, it is theirs. Another tab is
    found or opened, and that one is used."""
    run, context = a_run(ON_SITE)
    theirs = run.page()
    theirs.url = ELSEWHERE

    def open_documents(tab):
        tab.goto(ON_SITE)

    got = tabs.on_its_site(run, on_its_host, "Provider", open_documents)
    assert got is not theirs and tabs.is_own(got)
    assert not theirs.done, "their tab was neither loaded nor closed"


def test_a_tab_of_the_runs_own_off_the_site_is_opened_on_it_again():
    run, context = a_run()
    own = run.page()
    own.url = ELSEWHERE
    got = tabs.on_its_site(run, on_its_host, "Provider", lambda tab: tab.goto(ON_SITE))
    assert got is own and own.url == ON_SITE


def test_a_page_that_does_not_open_on_the_site_stops_the_run(capsys):
    run, context = a_run(ELSEWHERE)
    with pytest.raises(SystemExit) as stopped:
        tabs.on_its_site(run, on_its_host, "Provider", lambda tab: None)
    assert stopped.value.code == 0
    assert "documents page did not open" in capsys.readouterr().out
    own = [t for t in context.pages if tabs.is_own(t)]
    assert own and own[0].closed, "the blank tab the run opened is not left behind"
    assert not context.pages[0].done, "the other site's tab was never touched"


def test_a_tab_of_the_runs_own_is_never_taken_for_the_signed_in_tab(capsys):
    """A provider that keeps its session in the tab the person signed in
    with is never worked in a tab of the run's own, even once something,
    discovery for one, has loaded the site in it, since that tab never
    signed in."""
    run, context = a_run(ELSEWHERE)
    own = run.page()
    assert tabs.is_own(own)
    own.url = ON_SITE
    with pytest.raises(SystemExit):
        tabs.on_its_site(run, on_its_host, "Provider")
    assert "The Provider tab you signed in with is not open." in capsys.readouterr().out
    assert not own.closed, "a tab the run opened that is not blank is left for the person"


def test_a_tab_on_the_site_but_not_on_the_page_the_documents_come_from_is_sent_there():
    run, context = a_run("https://%s/home" % SITE_HOST)
    theirs = context.pages[0]

    def ready(tab):
        return urlsplit(tab.url).path == "/statements"

    got = tabs.on_its_site(run, on_its_host, "Provider", lambda tab: tab.goto(ON_SITE),
                           ready=ready)
    assert got is theirs and theirs.done == [("goto", ON_SITE)]


def test_a_tab_on_the_page_the_documents_come_from_is_not_loaded_again():
    run, context = a_run(ON_SITE)
    theirs = context.pages[0]
    got = tabs.on_its_site(run, on_its_host, "Provider", lambda tab: tab.goto(ON_SITE),
                           ready=lambda tab: urlsplit(tab.url).path == "/statements")
    assert got is theirs and not theirs.done


@pytest.mark.parametrize("url", ["", "about:blank", "not a url", None])
def test_an_address_that_cannot_be_read_is_not_on_the_site(url):
    context = Context()
    tab = Tab(url, context)
    assert not tabs.on_site(tab, on_its_host)
    tab.url = ON_SITE
    tab.closed = True
    assert not tabs.on_site(tab, on_its_host), "a closed tab is on no site"


# -- which of the person's tabs, when several are on the site (#272) ----------
#
# On PaperPull Server the browser brings back the tab of an old session
# first, dead and showing the sign-in, and each Open sign-in window opens
# another tab after it. The person signs in in the newest. A run that took
# the oldest said the provider had signed them out every time.

class Watched(Tab):
    """A tab that also notes a press, a reload and being brought forward,
    and whose address can be made to fail when read."""

    def __init__(self, url, context, signed_out=False, unreadable=False):
        super().__init__(url, context)
        self.signed_out = signed_out
        self.unreadable = unreadable

    def __getattribute__(self, name):
        if name == "url" and object.__getattribute__(self, "unreadable"):
            raise RuntimeError("the address could not be read")
        return object.__getattribute__(self, name)

    def click(self, *_a, **_kw):
        self.done.append("click")

    def reload(self, *_a, **_kw):
        self.done.append("reload")

    def bring_to_front(self):
        self.done.append("bring_to_front")


def watched(*specs):
    """A context holding a tab for each (url, signed_out) given, oldest
    first, the order the browser lists them in."""
    context = Context()
    for url, signed_out in specs:
        context.pages.append(Watched(url, context, signed_out=signed_out))
    return context


def checked(asked):
    """A signed-out check that notes every tab it is asked about."""
    def looks_signed_out(tab):
        asked.append(tab)
        return tab.signed_out
    return looks_signed_out


def on_the_site(context):
    return [t for t in context.pages if tabs.on_site(t, on_its_host)]


def test_of_three_tabs_the_newest_that_is_not_signed_out_is_taken():
    context = watched((ON_SITE, True), (ON_SITE, False), (ON_SITE, False))
    assert tabs.pick(context, on_the_site(context), checked([])) is context.pages[2]


def test_the_restored_dead_tab_first_is_passed_over_for_the_one_signed_in():
    """The tester's browser on Server, the dead tab first."""
    context = watched((ON_SITE, True), (ON_SITE, False))
    assert tabs.pick(context, on_the_site(context), checked([])) is context.pages[1]


def test_with_every_tab_signed_out_the_newest_is_taken_not_a_new_tab():
    """The newest is where the person signs in again."""
    context = watched((ON_SITE, True), (ON_SITE, True))
    got = tabs.pick(context, on_the_site(context), checked([]))
    assert got is context.pages[1] and not tabs.is_own(got)
    assert len(context.pages) == 2


def test_an_older_tab_signed_in_is_taken_over_a_newer_sign_in_left_open():
    context = watched((ON_SITE, False), (ON_SITE, True))
    assert tabs.pick(context, on_the_site(context), checked([])) is context.pages[0]


def test_with_no_tab_on_the_site_a_tab_of_the_runs_own_is_opened():
    context = watched((ELSEWHERE, False))
    elsewhere = context.pages[0]
    asked = []
    got = tabs.pick(context, on_the_site(context), checked(asked))
    assert tabs.is_own(got) and got is not elsewhere
    assert asked == [] and elsewhere.done == []


def test_only_the_tabs_the_apps_own_check_let_through_are_asked_about():
    context = watched((ON_SITE, False), ("https://%s.phish.example/" % SITE_HOST, False))
    asked = []
    got = tabs.pick(context, on_the_site(context), checked(asked))
    assert got is context.pages[0]
    assert context.pages[1] not in asked


def test_a_tab_that_cannot_be_read_or_checked_never_stops_the_pick():
    context = Context()
    healthy = Watched(ON_SITE, context)
    gone = Watched(ON_SITE, context)
    unreadable = Watched(ON_SITE, context)
    refuses = Watched(ON_SITE, context)
    context.pages[:] = [healthy, gone, unreadable, refuses]
    theirs = list(context.pages)
    gone.closed = True
    unreadable.unreadable = True

    def looks_signed_out(tab):
        if tab is refuses:
            raise RuntimeError("the page would not answer")
        return False

    assert tabs.pick(context, theirs, looks_signed_out) is healthy


def test_a_check_that_cannot_answer_is_never_taken_for_signed_in():
    context = watched((ON_SITE, False), (ON_SITE, False))
    newer = context.pages[1]

    def looks_signed_out(tab):
        if tab is newer:
            raise RuntimeError("the page would not answer")
        return False

    assert tabs.pick(context, on_the_site(context), looks_signed_out) is context.pages[0]


def test_nothing_is_done_to_any_tab_while_choosing():
    context = watched((ON_SITE, True), (ON_SITE, False), (ELSEWHERE, False))
    before = list(context.pages)
    tabs.pick(context, on_the_site(context), checked([]))
    assert context.pages == before
    assert all(t.done == [] for t in context.pages)


def test_with_no_check_the_newest_tab_on_the_site_is_taken():
    context = watched((ON_SITE, True), (ON_SITE, True), (ELSEWHERE, False))
    assert tabs.pick(context, on_the_site(context)) is context.pages[1]


def test_one_tab_is_taken_without_anything_read_from_it():
    context = watched((ON_SITE, True))
    asked = []
    assert tabs.pick(context, on_the_site(context), checked(asked)) is context.pages[0]
    assert asked == []


def test_without_the_browsers_own_list_newest_is_last_as_the_tabs_were_given():
    context = watched((ON_SITE, False), (ON_SITE, False), (ON_SITE, False))
    assert tabs.pick(context, on_the_site(context), checked([])) is context.pages[-1]
    assert tabs.pick(context, on_the_site(context), checked([]), "http://127.0.0.1:9") \
        is context.pages[-1], "a debugging address that does not answer leaves the order as given"


class Session:
    def __init__(self, tab):
        self.tab = tab

    def send(self, method, params=None):
        assert method == "Target.getTargetInfo"
        return {"targetInfo": {"targetId": self.tab.target}}

    def detach(self):
        pass


class Answer:
    def __init__(self, listed):
        self.body = __import__("json").dumps(
            [{"id": i, "type": "page"} for i in listed]).encode("utf-8")

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False


def test_newest_is_the_browsers_own_word_not_the_order_an_attach_gives(monkeypatch):
    """An attach lists tabs in no order at all, measured over a real attach,
    and the debugging address lists them the most recently used first. Ally's
    real-browser test holds this over an attach
    (test_a_run_takes_the_tab_signed_in.py)."""
    from paperpull_core import browser
    context = watched((ON_SITE, False), (ON_SITE, False), (ON_SITE, False))
    for n, tab in enumerate(context.pages):
        tab.target = "T%d" % n
    context.new_cdp_session = Session
    asked = []

    def listed(request, timeout):
        asked.append(request)
        return Answer(["T1", "T2", "T0"])

    monkeypatch.setattr(browser, "open_local", listed)
    got = tabs.pick(context, on_the_site(context), checked([]), "http://127.0.0.1:9333")
    assert got is context.pages[1]
    assert asked == ["http://127.0.0.1:9333/json/list"]
    assert all(t.done == [] for t in context.pages)


def test_a_tab_the_browsers_list_does_not_name_is_the_most_recently_used(monkeypatch):
    """Opened after the list was read. The others keep the browser's order,
    never the attach's."""
    from paperpull_core import browser
    context = watched((ON_SITE, False), (ON_SITE, False), (ON_SITE, False))
    first, unlisted, second = context.pages
    first.target, unlisted.target, second.target = "T0", "T2", "T1"
    context.new_cdp_session = Session
    monkeypatch.setattr(browser, "open_local", lambda request, timeout: Answer(["T1", "T0"]))
    assert tabs.pick(context, on_the_site(context), None, "http://127.0.0.1:9333") is unlisted
    assert tabs.pick(context, [first, second], None, "http://127.0.0.1:9333") is second


class PickingRun(Run):
    def page(self):
        if self._work_page is not None and not self._work_page.is_closed():
            return self._work_page
        self._work_page = tabs.pick(self.context, on_the_site(self.context), checked([]))
        return self._work_page


def test_a_tab_moved_off_the_site_mid_run_is_let_go_for_the_other_of_theirs():
    context = watched((ON_SITE, False), (ON_SITE, False))
    older, newer = context.pages
    run = PickingRun(context)
    assert run.page() is newer
    newer.url = ELSEWHERE
    got = tabs.on_its_site(run, on_its_host, "Provider")
    assert got is older and got is not newer
    assert newer.done == []


# -- a tab of the run's own opened behind the person's (new_tab background) ----

class _Session:
    """A DevTools session on the stand-in browser, which notes what it is sent."""

    def __init__(self, browser, tab=None):
        self.browser, self.tab = browser, tab

    def send(self, method, params=None):
        self.browser.sent.append((method, dict(params or {})))
        if method == "Target.getTargetInfo":
            return {"targetInfo": {"targetId": self.tab.target_id}}
        if method == "Target.createTarget":
            self.browser.made += 1
            target = "target-%d" % self.browser.made
            if self.browser.shows:
                tab = Tab("about:blank", self.browser.contexts[0])
                tab.target_id = target
                self.browser.contexts[0].pages.append(tab)
            return {"targetId": target}
        return {}

    def detach(self):
        self.browser.sent.append(("detach", {}))


class _Browser:
    def __init__(self, shows=True):
        self.contexts, self.sent, self.made, self.shows = [], [], 0, shows

    def new_browser_cdp_session(self):
        return _Session(self)


class _AttachedContext(Context):
    def __init__(self, browser):
        super().__init__()
        self.browser, self.new_pages = browser, 0
        browser.contexts.append(self)
        theirs = Tab(ON_SITE, self)
        theirs.target_id = "theirs"
        self.pages.append(theirs)

    def new_page(self):
        self.new_pages += 1
        return super().new_page()

    def new_cdp_session(self, tab):
        return _Session(self.browser, tab)


def test_a_new_tab_by_default_is_a_new_page_and_asks_the_browser_nothing():
    browser = _Browser()
    context = _AttachedContext(browser)
    tab = tabs.new_tab(context)
    assert context.new_pages == 1 and browser.sent == []
    assert tabs.is_own(tab) and tab in context.pages


def test_a_background_tab_is_made_behind_and_is_the_runs_own():
    browser = _Browser()
    context = _AttachedContext(browser)
    tab = tabs.new_tab(context, background=True)
    assert context.new_pages == 0
    assert ("Target.createTarget", {"url": "about:blank", "background": True}) in browser.sent
    assert tab.target_id == "target-1" and tabs.is_own(tab)
    assert not tabs.is_own(context.pages[0])
    assert all(m != "Target.closeTarget" for m, _ in browser.sent)


def test_a_background_tab_the_context_never_shows_is_closed_and_a_new_page_used(monkeypatch):
    monkeypatch.setattr(tabs.time, "sleep", lambda s: None)
    browser = _Browser(shows=False)
    context = _AttachedContext(browser)
    tab = tabs.new_tab(context, background=True)
    assert ("Target.closeTarget", {"targetId": "target-1"}) in browser.sent
    assert context.new_pages == 1 and tabs.is_own(tab)


@pytest.mark.parametrize("why", ["several contexts", "no browser", "refused"])
def test_a_background_tab_that_cannot_be_made_is_a_new_page(why):
    browser = _Browser()
    context = _AttachedContext(browser)
    if why == "several contexts":
        _AttachedContext(browser)
    elif why == "no browser":
        context.browser = None
    else:
        def refused():
            raise RuntimeError("not Chromium")
        browser.new_browser_cdp_session = refused
    tab = tabs.new_tab(context, background=True)
    assert context.new_pages == 1 and tabs.is_own(tab)
    assert all(m != "Target.createTarget" for m, _ in browser.sent)


def test_a_background_tab_made_before_an_error_is_closed(monkeypatch):
    """Something that raises after the tab is made, here reading the
    context's tabs, leaves no blank tab behind."""
    browser = _Browser(shows=False)
    context = _AttachedContext(browser)

    class Pages(list):
        def __iter__(self):
            raise RuntimeError("the browser went away")
    monkeypatch.setattr(context, "pages", Pages(context.pages))
    assert tabs._behind(context) is None
    assert ("Target.closeTarget", {"targetId": "target-1"}) in browser.sent
