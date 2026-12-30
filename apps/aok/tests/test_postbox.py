"""AOK's Postfach, listed from the answers the page's own calls bring and
each document asked for by its own address (#303).

Everything here is made up, in the shape the tester's recording shows: a
message, GET /in-and-outbox/postbox-entries/<uuid> on api.aok.de, with its
id, readAt, createdAt and attachments, and an attachment, GET
/in-and-outbox/attachments/<uuid>, answered with a PDF. The list call is
not in the recording, so its shape here is a guess, held to what the code
says it takes. No browser is started and nothing leaves this machine: a
stand-in page writes down everything asked of it, and every title, date
and id is invented.
"""
import json
import sys
from copy import copy
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfWriter

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

import storage  # noqa: F401  binds this provider's AppSpec
import aok_docs as app_mod
import aok_site as site

PAGE_URL = "https://meine.aok.de/postfach/inbox"
LIST_URL = "https://api.aok.de/in-and-outbox/postbox-entries?size=50"
E = {n: "%08x-aaaa-4bbb-8ccc-%012x" % (n, n) for n in range(1, 8)}
A = {n: "%08x-dddd-4eee-8fff-%012x" % (n, n) for n in range(1, 8)}
PRESSES = {"click", "dblclick", "tap", "check", "uncheck", "fill", "type", "press",
           "select_option", "dispatch_event", "set_input_files", "route"}


@pytest.fixture(autouse=True)
def _fresh_site():
    # What the site file keeps of one test is never there for the next.
    site.reset()
    yield
    site.reset()


def _pdf() -> bytes:
    document = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.write(document)
    return document.getvalue().ljust(4000, b" ")


PDF = _pdf()


def attachment(n, kind="application/pdf", day="2026-03-02T10:00:00Z", name="1234_abc.pdf"):
    return {"id": A[n], "fileName": name, "contentType": kind, "size": 100.0, "createdAt": day}


def entry(n, *, read="2026-03-03T08:00:00Z", attachments=None, subject=None, day="2026-03-01T09:00:00Z",
          **more):
    out = {"id": E[n], "entryType": "LETTER", "createdAt": day, "readAt": read}
    if attachments is not None:
        out["attachments"] = attachments
    if subject is not None:
        out["subject"] = subject
    out.update(more)
    return out


def listing(*entries, **paging):
    paging = paging if paging else {"totalElements": len(entries)}
    return dict({"content": list(entries)}, **paging)


class Resp:
    def __init__(self, url, body=b"", status=200, kind="application/json", method="GET"):
        self.url, self.status = url, status
        self.headers = {"content-type": kind}
        self._body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.request = type("Request", (), {"method": method})()
        self.disposed = False

    def body(self):
        return self._body

    def dispose(self):
        self.disposed = True


class Request:
    """context.request. Every GET is written down, and a reply is the one
    served for that address, or a 404."""

    def __init__(self, served):
        self.served, self.gets = served, []

    def get(self, url, **kw):
        self.gets.append((url, kw))
        got = self.served.get(url)
        if isinstance(got, Exception):
            raise got
        return got if got is not None else Resp(url, b"", 404, "text/plain")


class Session:
    """The DevTools session the guard holds the tab's answers with."""

    def __init__(self):
        self.sent = []
        self.handlers = {}

    def send(self, name, params=None):
        self.sent.append((name, params))
        return {"frameTree": {"frame": {"id": "main"}}}

    def on(self, name, handler):
        self.handlers[name] = handler

    def detach(self):
        self.sent.append(("detach", None))


class Page:
    """A stand-in for the open Postfach tab. A reload brings `answers`
    through the listener the app put on it."""

    def __init__(self, url=PAGE_URL, answers=(), served=None, dialog=False, after=None,
                 password=0, idle=True, status=None, counts=None):
        self.url, self.answers, self.dialog, self.after = url, list(answers), dialog, after
        self.password, self.idle = password, idle
        # The status the page's own load is answered with, and what the page
        # holds when counted after it.
        self.status, self.counts = status, counts
        self.listeners, self.asked = [], []
        self.main_frame, self.frames = self, [self]
        self.session = Session()
        self.context = type("Context", (), {})()
        # The usual one-page inbox stays the same unless a test serves a fresh answer.
        if len(self.answers) == 1 and self.answers[0].url == LIST_URL and LIST_URL not in (served or {}):
            served = {**(served or {}), LIST_URL: copy(self.answers[0])}
        self.context.request = Request(served or {})
        self.context.new_cdp_session = lambda page: self.session

    def on(self, name, handler):
        self.listeners.append((name, handler))

    def route(self, pattern, handler):
        pass

    def unroute(self, pattern, handler=None):
        pass

    def reload(self, **kw):
        self.asked.append(("reload", kw.get("wait_until")))
        if self.status is not None:
            self.session.handlers["Fetch.requestPaused"](
                {"requestId": "r", "frameId": "main", "responseStatusCode": self.status})
        for response in self.answers:
            for name, handler in self.listeners:
                if name == "response":
                    handler(response)
        if self.after:
            self.url = self.after

    def wait_for_load_state(self, state, timeout=0):
        if not self.idle:
            raise RuntimeError("timeout")

    def wait_for_timeout(self, ms):
        pass

    def evaluate(self, js, *a):
        if js is site._AFTER_RELOAD_JS and self.counts is not None:
            return self.counts
        return self.dialog

    def locator(self, selector):
        page = self

        class Loc:
            def count(self):
                return page.password if "password" in selector else 0
        return Loc()

    def __getattr__(self, name):
        if name in PRESSES:
            def press(*a, **k):
                self.asked.append((name, a))
            return press
        raise AttributeError(name)


def detail_of(n, *attachments, **more):
    return Resp(site.API_BASE + "/postbox-entries/" + E[n],
                dict(entry(n, attachments=list(attachments)), **more))


def stops(page, guard, call=None):
    with pytest.raises((site.ListStopped, site.DownloadStopped)) as stop:
        (call or site.list_documents)(page)
    assert stop.value.guard == guard, stop.value.guard


def served_list(*entries, **paging):
    return Resp(LIST_URL, listing(*entries, **paging))


# -- the list ---------------------------------------------------------------------

def test_a_read_entry_with_its_attachments_gives_each_pdf_as_a_document_and_nothing_is_asked():
    page = Page(answers=[served_list(
        entry(1, attachments=[attachment(1), attachment(2, kind="image/png"),
                              attachment(3, day="2026-04-05T00:00:00Z")]),
        entry(2, read=None, attachments=[attachment(4)]),
        entry(3))])
    got = site.list_documents(page)
    assert [(d["id"], d["date"], d["title"]) for d in got] == [
        (A[1], "2026-03-02", "1234_abc"), (A[3], "2026-04-05", "1234_abc")]
    # No message is ever opened, not even one shown as read without its attachments.
    assert page.context.request.gets == []
    assert site.left_aside() == {"unread": 1, "unclear": 0, "own_page": 1, "own_address": 0}
    assert site.postbox_facts(page)["entries_need_own_page"] == 1
    assert page.asked == [("reload", "domcontentloaded")]


def test_a_list_entry_that_holds_its_attachments_needs_no_further_call():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)], subject="Beitragsbescheinigung 2025"))])
    got = site.collect_documents(page)
    assert [(d["document_id"], d["title"]) for d in got] == [(A[1], "Beitragsbescheinigung 2025")]
    assert page.context.request.gets == []


def test_the_date_is_the_attachments_and_otherwise_the_entrys():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1, day="")]))])
    assert [d["date"] for d in site.list_documents(page)] == ["2026-03-01"]
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1, day="")], day=""))])
    stops(page, "unrecognized_date")


def test_a_period_filters_what_is_taken():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]),
                                     entry(2, attachments=[attachment(2, day="2025-01-02T00:00:00Z")]))])
    assert [d["document_id"] for d in site.collect_documents(page, keep=lambda d: d >= "2026-01-01")] == [A[1]]


@pytest.mark.parametrize("paging", [
    {"totalElements": 1}, {"total": 1}, {"hasNext": False, "number": 0},
    {"last": True, "first": True},
    {"totalPages": 1}, {"page": {"totalElements": 1}},
    {"meta": {"pagination": 1, "hasMore": False, "page": 0}},
])
def test_a_list_is_whole_only_when_it_says_so(paging):
    page = Page(answers=[Resp(LIST_URL, dict({"content": [entry(1, attachments=[attachment(1)])]}, **paging))])
    assert len(site.list_documents(page)) == 1


@pytest.mark.parametrize("body, guard", [
    ({"content": [entry(1, attachments=[])]}, "list_not_known_whole"),
    ([entry(1, attachments=[])], "list_not_known_whole"),
    ({"content": [entry(1, attachments=[])], "totalElements": 5}, "list_total_wrong"),
    ({"content": [entry(1, attachments=[])], "count": 1}, "list_keys_unknown"),
    ({"content": [entry(1, attachments=[])], "hasNext": False}, "list_not_known_whole"),
    ({"content": [entry(1, attachments=[])], "last": True}, "list_not_known_whole"),
    ({"content": [entry(1, attachments=[])], "totalElements": 1, "nextCursor": "abc"},
     "further_page_shown"),
    ({"content": [entry(1, attachments=[])], "totalElements": 1, "next": "/x?page=2"},
     "further_page_shown"),
    ({"content": [entry(1, attachments=[])], "totalElements": 1, "_links": {"next": {"href": "x"}}},
     "further_page_shown"),
    ({"content": [entry(1, attachments=[])], "last": True, "first": False, "number": 3},
     "list_not_first_page"),
    ({"content": [entry(1, attachments=[])], "totalElements": 1, "number": 2},
     "list_not_first_page"),
    ({"content": [entry(1, attachments=[])], "hasNext": True}, "further_page_shown"),
    ({"content": [entry(1, attachments=[])], "last": False}, "further_page_shown"),
    ({"content": [entry(1, attachments=[])], "totalPages": 3}, "further_page_shown"),
    ({"content": [], "items": [], "totalElements": 0}, "list_shape_unrecognized"),
    ("text", "list_shape_unrecognized"),
    ({"content": ["x"], "totalElements": 1}, "entry_unrecognized"),
    ({"content": [{"readAt": None}], "totalElements": 1}, "entry_id_unrecognized"),
    ({"content": [entry(1, attachments=[]), entry(1, attachments=[])], "totalElements": 2},
     "entry_id_shared"),
    ({"content": [{"id": E[1], "createdAt": "2026-03-01", "attachments": []}], "totalElements": 1},
     "read_state_unknown"),
])
def test_a_list_that_is_not_whole_or_not_readable_stops(body, guard):
    stops(Page(answers=[Resp(LIST_URL, body)]), guard)


def test_a_read_mark_may_also_be_a_flag():
    page = Page(answers=[served_list(
        {"id": E[1], "read": True, "createdAt": "2026-03-01", "attachments": [attachment(1)]},
        {"id": E[2], "isRead": False, "createdAt": "2026-03-01", "attachments": [attachment(2)]})])
    assert [d["id"] for d in site.list_documents(page)] == [A[1]]
    assert site.left_aside()["unread"] == 1


def test_an_attachment_without_a_uuid_stops_the_list():
    bad = dict(attachment(1), id="../../x")
    stops(Page(answers=[served_list(entry(1, attachments=[bad]))]), "attachment_id_unrecognized")


def test_two_documents_with_one_id_stop_the_list():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]),
                                     entry(2, attachments=[attachment(1)]))])
    stops(page, "document_id_shared")


def test_a_list_nobody_heard_stops_and_so_do_two_different_ones():
    stops(Page(answers=[]), "list_not_found")
    other = Resp("https://api.aok.de/in-and-outbox/postbox-entries?size=5",
                 listing(entry(2, attachments=[])))
    stops(Page(answers=[served_list(), other]), "several_lists")
    # The same URL answering differently is two lists as well.
    same = Resp(LIST_URL, listing(entry(2, attachments=[])))
    stops(Page(answers=[served_list(), same]), "several_lists")
    # Two replies that carry the same entries are one list.
    twin = Resp(LIST_URL + "&sort=createdAt", listing())
    assert site.list_documents(Page(answers=[served_list(), twin])) == []


COUNTS = {"script": 2, "script_with_an_address": 1, "style_links": 1, "images": 0,
          "headings": 1, "forms": 0, "frames": 0, "body_children": 3,
          "title_has_words": True, "noscript_notice": False}


def the_failure_file(tmp_path):
    (written,) = (tmp_path / "out").rglob("failure-*.json")
    text = written.read_text(encoding="utf-8")
    return json.loads(text), text


@pytest.mark.parametrize("status, word", [
    (200, "ok"), (403, "client_error"), (404, "client_error"),
    (503, "site_error"), (None, "not_seen"), (204, "ok")])
def test_a_load_that_heard_no_list_says_what_it_was_answered_with_and_holds(status, word):
    # The failure a tester sent on 0.79.0 (#303): the tab was still at the
    # Postfach's address and no list call came, on a page of two links.
    page = Page(answers=[], status=status, counts=COUNTS)
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "list_not_found"
    facts = site.shape_facts()
    assert facts["list_answers"] == 0 and facts["reload_answer"] == {word: True}
    if status != 200:
        # No new document came, so the tab may hold the page from before.
        assert "after_reload" not in facts
        return
    held = facts["after_reload"]
    assert held["dialog_shown"] is False and held["style_links"] == 1
    assert held["title_has_words"] is True and held["script"] == 2
    assert all(isinstance(v, (bool, int)) for v in held.values())


@pytest.mark.parametrize("status, word", [(200, "ok"), (503, "site_error"),
                                          (418, "client_error"), (None, "not_seen"),
                                          (204, "ok")])
def test_what_the_failure_file_says_of_a_load_that_heard_no_list_as_it_is_written(
        status, word, tmp_path, monkeypatch):
    app = _app(tmp_path, "--discover")
    page = Page(answers=[], status=status, counts=COUNTS)
    monkeypatch.setattr(app, "page", lambda: page)
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    report, text = the_failure_file(tmp_path)
    extra = report["extra"]
    assert extra["list_not_found"] is True and extra["reload_answer"] == {word: True}
    if status == 200:
        assert extra["after_reload"] == dict(COUNTS, dialog_shown=False)
    else:
        assert "after_reload" not in extra


class Closed(Page):
    """A tab that cannot be read, as one closed during the count."""

    def evaluate(self, js, *a):
        if self.asked:      # after the reload was asked for
            raise RuntimeError("the tab is closed")
        return super().evaluate(js, *a)


def test_a_page_that_cannot_be_read_after_the_load_is_not_a_dialog_showing(
        tmp_path, monkeypatch):
    app = _app(tmp_path, "--discover")
    page = Closed(answers=[], status=200)
    monkeypatch.setattr(app, "page", lambda: page)
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    extra = the_failure_file(tmp_path)[0]["extra"]
    assert extra["after_reload"] == {"page_not_readable": True}


def test_a_load_answered_and_then_not_settling_keeps_how_it_was_answered(tmp_path, monkeypatch):
    for n, (status, word) in enumerate(((200, "ok"), (503, "site_error"))):
        folder = tmp_path / str(n)
        folder.mkdir()
        app = _app(folder, "--discover")
        page = Page(answers=[served_list()], idle=False, status=status, counts=COUNTS)
        monkeypatch.setattr(app, "page", lambda page=page: page)
        with pytest.raises(SystemExit):
            app.cmd_discover(quiet=True)
        report, _ = the_failure_file(folder)
        assert report["extra"]["network_not_idle"] is True
        assert report["extra"]["reload_answer"] == {word: True}


def test_a_load_that_renders_and_never_settles_with_no_list_still_counts_the_page(
        tmp_path, monkeypatch):
    app = _app(tmp_path, "--discover")
    page = Page(answers=[], idle=False, status=200, counts=COUNTS)
    monkeypatch.setattr(app, "page", lambda: page)
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    report, _ = the_failure_file(tmp_path)
    extra = report["extra"]
    assert extra["network_not_idle"] is True and extra["reload_answer"] == {"ok": True}
    assert extra["after_reload"] == dict(COUNTS, dialog_shown=False)


def test_a_reload_that_timed_out_before_any_answer_counts_nothing_of_the_old_page(
        tmp_path, monkeypatch):
    app = _app(tmp_path, "--discover")
    page = Page(answers=[], idle=False, status=None, counts=COUNTS)
    monkeypatch.setattr(app, "page", lambda: page)
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    extra = the_failure_file(tmp_path)[0]["extra"]
    assert extra["network_not_idle"] is True and extra["reload_answer"] == {"not_seen": True}
    assert "after_reload" not in extra


def test_more_than_twenty_named_parameters_keep_twenty_and_count_the_rest_as_written(
        tmp_path, monkeypatch):
    names = list(site.NAMED_QUERY_PARAMS)
    pairs = [n for n in names if n not in site.SIZE_PARAMS and n not in site.START_PARAMS
             and n not in site.SORT_PARAMS][:25]
    assert len(pairs) == 25
    app = _app(tmp_path, "--discover")
    url = ("https://api.aok.de/in-and-outbox/postbox-entries?page=0&size=10&"
           + "&".join(n + "=7" for n in pairs))
    page = Page(answers=[Resp(url, listing())])
    monkeypatch.setattr(app, "page", lambda: page)
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    extra = the_failure_file(tmp_path)[0]["extra"]
    assert len(extra["query_named"]) == 20 and extra["query_named_left_out"] == 5
    assert [e["entry"] for e in extra["query_named"]] == [
        site.NAMED_QUERY_PARAMS.index(n) + 1 for n in pairs[:20]]


def test_a_page_that_cannot_be_counted_after_the_load_still_stops_as_before():
    page = Page(answers=[], counts=None, status=200)
    stops(page, "list_not_found")
    assert site.shape_facts()["after_reload"] == {"dialog_shown": False}


def test_an_unexplained_query_names_only_what_is_on_the_fixed_list_and_counts_the_rest_as_place_nought():
    url = ("https://api.aok.de/in-and-outbox/postbox-entries?page=0&size=10&"
           "filter=anything&Zk9x=secret&sort=createdAt,desc&type=7&pageNumber=2")
    page = Page(answers=[Resp(url, listing())])
    stops(page, "list_query_unknown")
    facts = site.shape_facts()
    assert facts["query_params"] == 7 and facts["query_unexplained"] == 4
    assert facts["query_named"] == [
        {"entry": site.NAMED_QUERY_PARAMS.index("filter") + 1, "kind": "word"},
        {"entry": 0, "kind": "word"},
        {"entry": site.NAMED_QUERY_PARAMS.index("type") + 1, "kind": "number"},
        {"entry": site.NAMED_QUERY_PARAMS.index("pagenumber") + 1, "kind": "number"}]
    assert "secret" not in repr(facts) and "Zk9x" not in repr(facts)


@pytest.mark.parametrize("query, named", [
    ("filter=true&tenant=7", [("filter", "yes or no"), ("tenant", "number")]),
    ("q=&folder=sent&token=0f3a9c1d-aaaa-4bbb-8ccc-123456789abc",
     [("q", "empty"), ("folder", "word"), ("token", "id code")]),
    ("Zk9x=hunter2&year=2026-x1", [(None, "other"), ("year", "other")])])
def test_the_failure_file_says_which_listed_parameter_with_what_kind_of_value_as_written(
        query, named, tmp_path, monkeypatch):
    app = _app(tmp_path, "--discover")
    url = "https://api.aok.de/in-and-outbox/postbox-entries?page=0&size=10&" + query
    page = Page(answers=[Resp(url, listing())])
    monkeypatch.setattr(app, "page", lambda: page)
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    report, text = the_failure_file(tmp_path)
    extra = report["extra"]
    assert extra["list_query_unknown"] is True
    assert extra["query_named"] == [
        {"entry": site.NAMED_QUERY_PARAMS.index(name) + 1 if name else 0, "kind": kind}
        for name, kind in named]
    for private in ("hunter2", "Zk9x", "zk9x", "0f3a9c1d", "123456789abc", "sent", "tenant",
                    "2026-x1", "folder"):
        assert private not in text, private


def test_calls_that_are_not_the_list_are_not_heard():
    page = Page(answers=[Resp("https://api.aok.de/in-and-outbox/config", {}),
                         Resp("https://evil.test/in-and-outbox/postbox-entries", {}),
                         Resp("https://api.aok.de/in-and-outbox/postbox-entries/" + E[1], {}),
                         Resp(LIST_URL, listing(), method="POST")])
    stops(page, "list_not_found")


@pytest.mark.parametrize("answer, guard", [
    (Resp(LIST_URL, {}, 401), "list_refused"),
    (Resp(LIST_URL, {}, 403), "list_refused"),
    (Resp(LIST_URL, {}, 500), "list_not_json"),
    (Resp(LIST_URL, b"<html>", 200, "text/html"), "list_not_json"),
    (Resp(LIST_URL, b"{", 200), "list_unreadable"),
])
def test_a_list_answer_that_is_not_a_list_stops(answer, guard):
    stops(Page(answers=[answer]), guard)


def test_a_postbox_that_moves_when_loaded_again_stops_the_list():
    stops(Page(answers=[served_list()], after="https://meine.aok.de/postfach/login"), "postbox_moved")
    stops(Page(answers=[served_list()], after="https://meine.aok.de/postfach/other"), "postbox_moved")
    stops(Page(answers=[served_list()], idle=False), "network_not_idle")


@pytest.mark.parametrize("url, guard", [
    ("https://meine.aok.de/postfach/login", "postbox_not_signed_in"),
    ("https://www.aok.de/postfach/inbox", "postbox_not_signed_in"),
    ("https://meine.aok.de/mein/profil", "postbox_not_open"),
    ("https://api.aok.de/postfach/inbox", "postbox_not_open"),
])
def test_a_tab_that_is_not_the_postbox_is_never_loaded_again(url, guard):
    page = Page(url, answers=[served_list()])
    stops(page, guard)
    assert not page.asked


def test_a_dialog_over_the_page_stops_the_list_before_anything_is_loaded():
    page = Page(answers=[served_list()], dialog=True)
    stops(page, "dialog_shown")
    assert not page.asked


def test_a_read_entry_without_its_attachments_is_left_counted_and_never_opened():
    page = Page(answers=[served_list(entry(1), entry(2, attachments=[attachment(2)]))])
    assert [d["id"] for d in site.list_documents(page)] == [A[2]]
    assert page.context.request.gets == []
    assert site.shape_facts()["entries_need_own_page"] == 1


def test_nothing_is_pressed_to_list():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]))])
    site.list_documents(page)
    assert not [a for a in page.asked if a[0] in PRESSES]


def test_the_facts_are_counts_and_yes_or_no_only():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1), attachment(2, kind="image/png")]),
                                     entry(2, read=None))])
    site.list_documents(page)
    facts = site.postbox_facts(page)
    assert facts["entries"] == 2 and facts["read"] == 1 and facts["unread"] == 1
    assert facts["pdf_attachments"] == 1 and facts["other_attachments"] == 1
    assert facts["whole_by"] == {"total": True} and facts["postbox_open"] is True
    assert all(isinstance(v, (int, bool, dict)) for v in facts.values())
    text = json.dumps(facts)
    assert E[1] not in text and A[1] not in text and "abc" not in text


# -- the hosts and the addresses ----------------------------------------------------

def test_only_the_two_hosts_the_recording_shows_are_allowed():
    assert site.is_safe_url("https://meine.aok.de/postfach/inbox")
    assert site.is_safe_url("https://api.aok.de/in-and-outbox/x")
    for bad in ("http://api.aok.de/x", "https://api.aok.de:8443/x", "https://www.aok.de/",
                "https://x.api.aok.de/", "https://api.aok.de.evil.test/", "https://u@api.aok.de/",
                "https://aok.de/", "https://login.meine.aok.de/"):
        assert not site.is_safe_url(bad), bad


def test_the_document_address_is_built_from_a_uuid_alone():
    assert site.document_address(A[1].upper()) == site.API_BASE + "/attachments/" + A[1]
    for bad in ("", "../x", A[1] + "/..", A[1][:-1], A[1] + "?a=1", "https://evil.test/" + A[1], None):
        with pytest.raises(site.DownloadStopped) as stop:
            site.document_address(bad)
        assert stop.value.guard == "document_id_refused"


# -- a document --------------------------------------------------------------------

def _download(page, tmp_path, document_id=A[1]):
    return site.download_document(page, "t", "2026-03-02", tmp_path / "x.pdf", document_id=document_id)


def _serve(tmp_path, answer):
    # The list this page's own reload brings, which shows the message as read.
    return Page(answers=[served_list(entry(1, attachments=[attachment(1)]))], served={site.API_BASE + "/attachments/" + A[1]: answer})


def test_a_whole_pdf_is_asked_for_once_and_saved(tmp_path):
    reply = Resp("x", PDF, kind="application/pdf")
    page = _serve(tmp_path, reply)
    assert _download(page, tmp_path) is True
    assert (tmp_path / "x.pdf").read_bytes() == PDF
    assert [(u, kw["max_redirects"]) for u, kw in page.context.request.gets] == [
        (LIST_URL, 0), (site.API_BASE + "/attachments/" + A[1], 0)]
    assert reply.disposed
    assert not [a for a in page.asked if a[0] in PRESSES]


@pytest.mark.parametrize("answer, guard", [
    (Resp("x", b"", 302), "download_redirected"),
    (Resp("x", b"", 401), "download_refused"),
    (Resp("x", b"", 403), "download_refused"),
    (Resp("x", b"", 429), "download_rate_limit"),
    (Resp("x", b"<html>", 200, "text/html"), "download_was_page"),
    (Resp("x", b"{}", 200, "application/json"), "download_not_pdf"),
    (Resp("x", b"not a pdf", 200, "application/pdf"), "download_not_pdf"),
])
def test_an_answer_that_is_not_the_document_stops_the_run(tmp_path, answer, guard):
    page = _serve(tmp_path, answer)
    stops(page, guard, lambda p: _download(p, tmp_path))
    assert not (tmp_path / "x.pdf").exists()


def test_an_answer_of_another_status_fails_this_document_alone(tmp_path):
    assert _download(_serve(tmp_path, Resp("x", b"", 404, "text/plain")), tmp_path) is False
    site.reset()
    assert _download(_serve(tmp_path, RuntimeError("boom")), tmp_path) is False


def test_a_file_already_there_is_never_written_over(tmp_path):
    (tmp_path / "x.pdf").write_bytes(b"mine")
    page = _serve(tmp_path, Resp("x", PDF, kind="application/pdf"))
    stops(page, "file_already_there", lambda p: _download(p, tmp_path))
    assert (tmp_path / "x.pdf").read_bytes() == b"mine" and page.context.request.gets == []


def test_no_id_or_a_tab_that_is_signed_out_asks_for_nothing(tmp_path):
    page = _serve(tmp_path, Resp("x", PDF, kind="application/pdf"))
    stops(page, "document_id_not_recorded", lambda p: _download(p, tmp_path, document_id=""))
    out = Page("https://meine.aok.de/postfach/login")
    stops(out, "postbox_not_signed_in", lambda p: _download(p, tmp_path))
    assert page.context.request.gets == [] and out.context.request.gets == []


# -- the app -------------------------------------------------------------------------

def _app(tmp_path, *argv):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5}), encoding="utf-8")
    args = app_mod.build_parser().parse_args([*argv, "--config", str(cfg)])
    return app_mod.App(args)


def test_discover_records_each_document_by_its_attachment_id(tmp_path, monkeypatch):
    app = _app(tmp_path, "--discover")
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)], subject="Mitgliedsbescheinigung"),
                                     entry(2, attachments=[attachment(2)], subject="Mitgliedsbescheinigung"))])
    monkeypatch.setattr(app, "page", lambda: page)
    app.cmd_discover(quiet=True)
    keys = sorted(app.discovery.data)
    assert keys == sorted("id:" + A[n] for n in (1, 2))
    # A second discovery of the same list finds nothing new.
    app.cmd_discover(quiet=True)
    assert sorted(app.discovery.data) == keys


def test_a_stopped_list_writes_a_failure_file_naming_the_guard_and_no_word_of_the_postbox(
        tmp_path, monkeypatch, capsys):
    app = _app(tmp_path, "--discover")
    page = Page(answers=[Resp(LIST_URL, {"content": [entry(1, subject="Geheimer Betreff")]})])
    monkeypatch.setattr(app, "page", lambda: page)
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    written = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "out").rglob("failure-*.json"))
    assert "list_not_known_whole" in written
    assert "Geheimer" not in written and E[1] not in written
    assert "Geheimer" not in capsys.readouterr().out


def test_a_run_saves_through_delivery_as_it_is_signed(tmp_path, monkeypatch):
    from paperpull_core import testkit
    strict = testkit.StrictDelivery().install(monkeypatch)
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)], subject="Mitgliedsbescheinigung"))],
                served={site.API_BASE + "/attachments/" + A[1]: Resp("x", PDF, kind="application/pdf")})
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(app_mod.App, "_on_its_site", lambda self: page)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5}), encoding="utf-8")
    assert app_mod.main(["--config", str(cfg), "--all", "--yes"]) == 0
    assert [call.name for call in strict.calls] == ["place"]
    assert strict.calls[0].arguments["data"] == PDF
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1


@pytest.mark.parametrize("query", ["page=2", "continuationToken=opaque", "offset=20", "filter=x",
                                   "folder=sent", "cursor=", "size=0", "size=x"])
def test_a_list_call_is_the_first_page_only_when_its_query_is_explained(query):
    body = dict(listing(entry(1, attachments=[]), total=1), last=True)
    url = "https://api.aok.de/in-and-outbox/postbox-entries?" + query
    stops(Page(answers=[Resp(url, body)]), "list_query_unknown")


@pytest.mark.parametrize("query", ["", "size=50", "size=50&page=0&sort=createdAt", "offset=0"])
def test_a_list_call_with_an_explained_query_may_be_whole(query):
    url = "https://api.aok.de/in-and-outbox/postbox-entries" + ("?" + query if query else "")
    assert site.list_documents(Page(answers=[Resp(url, listing())])) == []


@pytest.mark.parametrize("marks, read", [
    ({"readAt": "2026-03-03T08:00:00Z", "isRead": False}, False),
    ({"readAt": "2026-03-03T08:00:00Z", "read": False}, False),
    ({"readAt": None, "isRead": True}, False),
    ({"readAt": "2026-03-03T08:00:00Z", "isRead": True}, True),
])
def test_an_explicit_unread_flag_wins_over_a_read_time_and_conflicts_are_unread(marks, read):
    body = dict(entry(1, attachments=[attachment(1)]), **marks)
    page = Page(answers=[Resp(LIST_URL, listing(body))])
    assert bool(site.list_documents(page)) is read
    assert page.context.request.gets == []


def test_an_unread_flag_stops_the_detail_call_for_an_entry_with_no_attachments_listed():
    body = dict(entry(1), isRead=False)
    page = Page(answers=[Resp(LIST_URL, listing(body))])
    assert site.list_documents(page) == []
    assert page.context.request.gets == []


@pytest.mark.parametrize("kind", ["", "application/octet-stream"])
def test_an_attachment_of_no_known_type_is_asked_for_and_kept_only_as_a_whole_pdf(kind, tmp_path):
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1, kind=kind)]))],
                served={site.API_BASE + "/attachments/" + A[1]:
                        Resp("x", PDF, kind=kind or "application/octet-stream")})
    assert [d["id"] for d in site.list_documents(page)] == [A[1]]
    assert _download(page, tmp_path) is True
    bad = Page(answers=[served_list(entry(1, attachments=[attachment(1, kind=kind)]))],
               served={site.API_BASE + "/attachments/" + A[1]:
                       Resp("x", b"MZ not a pdf", kind="application/octet-stream")})
    site.list_documents(bad)
    other = tmp_path / "other"
    other.mkdir()
    assert _download(bad, other) is False
    assert not (other / "x.pdf").exists()


def test_an_attachment_that_names_another_type_is_left_and_counted():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1, kind="image/png")]))])
    assert site.list_documents(page) == []
    assert site.postbox_facts(page)["other_attachments"] == 1


def test_a_document_not_shown_as_read_by_the_current_list_is_never_asked_for(tmp_path):
    first = Page(answers=[served_list(entry(1, attachments=[attachment(1)]))])
    assert [d["id"] for d in site.list_documents(first)] == [A[1]]
    # The same entry, unread now, in the next list of this run.
    again = Page(answers=[served_list(entry(1, read=None, attachments=[attachment(1)]))],
                 served={site.API_BASE + "/attachments/" + A[1]: Resp("x", PDF, kind="application/pdf")})
    site.list_documents(again)
    assert _download(again, tmp_path) == site.LEFT_UNREAD
    assert again.context.request.gets == []


def test_with_no_list_read_in_this_run_one_is_read_before_a_document_is_asked_for(tmp_path):
    site._SHOWN_READ = None
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]))],
                served={site.API_BASE + "/attachments/" + A[1]: Resp("x", PDF, kind="application/pdf")})
    assert _download(page, tmp_path) is True
    assert page.asked == [("reload", "domcontentloaded")]


def _two_runs(tmp_path, monkeypatch, command):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5}), encoding="utf-8")
    served = {site.API_BASE + "/attachments/" + A[1]: Resp("x", PDF, kind="application/pdf")}
    # Run one only discovers a message that is read.
    one = Page(answers=[served_list(entry(1, attachments=[attachment(1)], subject="Beitragsbescheinigung"))],
               served=served)
    monkeypatch.setattr(app_mod.App, "page", lambda self: one)
    app_mod.main(["--config", str(cfg), "--discover"])
    # Before run two it was marked unread at AOK.
    two = Page(answers=[served_list(entry(1, read=None, attachments=[attachment(1)],
                                          subject="Beitragsbescheinigung"))], served=served)
    monkeypatch.setattr(app_mod.App, "page", lambda self: two)
    monkeypatch.setattr(app_mod.App, "_on_its_site", lambda self: two)
    site._SHOWN_READ = None
    app_mod.main(["--config", str(cfg), command] + (["--yes"] if command == "--all" else []))
    return two


@pytest.mark.parametrize("command", ["--all", "--resume"])
def test_a_saved_entry_the_fresh_list_does_not_show_as_read_is_left_across_two_runs(
        tmp_path, monkeypatch, command, capsys):
    two = _two_runs(tmp_path, monkeypatch, command)
    assert two.context.request.gets == []
    assert not list((tmp_path / "out").rglob("*.pdf"))


@pytest.mark.parametrize("subject", ["Schreiben", "Mitteilung", "Information zu Ihrer Versicherung"])
def test_a_letter_is_reachable_under_message_and_not_filed_as_a_statement(tmp_path, subject):
    app = _app(tmp_path, "--discover")
    app.config["document_types"] = ["Message"]
    kind = app._kind({"title": subject})
    assert kind is not None and kind[1] == "Message"
    app.config["document_types"] = ["Statement"]
    assert app._kind({"title": subject}) is None


# -- the Postfach load, held in a real browser ----------------------------------------

@pytest.fixture
def made_up_provider(monkeypatch):
    """A made-up provider at localhost, and another site at 127.0.0.1 that
    must never be asked. The guard of this test allows the provider alone,
    the way the app's allows its own hosts alone."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    asked = {"other": 0, "gets": 0, "posts": 0, "anmelden": 0}
    mode = {"inbox": "plain"}

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            asked["other"] += 1
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    other = ThreadingHTTPServer(("127.0.0.1", 0), Other)
    target = "http://127.0.0.1:%d/elsewhere" % other.server_port

    class Own(BaseHTTPRequestHandler):
        def _page(self, body):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body.encode())

        def do_GET(self):
            if self.path == "/postfach/inbox":
                asked["gets"] += 1
                if mode["inbox"] == "slow":
                    import time
                    time.sleep(2)
                if mode["inbox"] in ("redirect", "slow"):
                    self.send_response(302)
                    self.send_header("Location", target)
                    self.end_headers()
                elif mode["inbox"] == "refresh":
                    self._page('<meta http-equiv="refresh" content="1;url=%s">Postfach' % target)
                elif mode["inbox"] == "script_same":
                    self._page('<script>setTimeout(() => location = "/anmelden", 600)</script>')
                elif mode["inbox"] == "script":
                    self._page('<script>setTimeout(() => location = "%s", 800)</script>' % target)
                else:
                    self._page("<p>Postfach</p>")
            elif self.path == "/anmelden":
                asked["anmelden"] += 1
                self._page("<p>sign in</p>")
            elif self.path == "/form":
                self._page('<form id=f method=post action="/postfach/inbox"></form>'
                           '<script>f.submit()</script>')
            else:
                self._page("<p>x</p>")

        def do_POST(self):
            asked["posts"] += 1
            self._page("<p>Postfach, after a form</p>")

        def log_message(self, *a):
            pass
    own = ThreadingHTTPServer(("localhost", 0), Own)
    base = "http://localhost:%d" % own.server_port
    for server in (other, own):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(site, "is_safe_url", lambda url: (url or "").startswith(base + "/"))
    monkeypatch.setattr(site, "is_postbox", lambda page: (page.url or "").endswith("/postfach/inbox"))
    monkeypatch.setattr(site, "SETTLE_AFTER_MS", 2500)
    yield base, mode, asked
    for server in (other, own):
        server.shutdown()


def _reload_in_a_browser(base, start, check):
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base + start)
            before = page.url
            with site._Guard(page) as guard:
                try:
                    site._reload(page, guard, before)
                    raised = None
                except site.ListStopped as stop:
                    raised = stop
                check(page, guard, raised)
        finally:
            browser.close()


def test_a_plain_load_goes_through(made_up_provider):
    base, mode, asked = made_up_provider

    def check(page, guard, raised):
        assert raised is None and guard.stopped == []
    _reload_in_a_browser(base, "/postfach/inbox", check)
    assert asked["other"] == 0 and asked["gets"] == 2


@pytest.mark.parametrize("how", ["redirect", "refresh", "script"])
def test_a_load_that_sends_the_tab_on_never_asks_the_other_address(made_up_provider, how):
    """At once by a 302, after a second by a meta refresh, or after a script
    timer, the tab is never sent to another host, and the run says to sign in
    again."""
    base, mode, asked = made_up_provider
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base + "/postfach/inbox")
            before = page.url
            mode["inbox"] = how
            with site._Guard(page) as guard:
                with pytest.raises(site.SessionExpired) as stop:
                    site._reload(page, guard, before)
                assert stop.value.guard in ("reload_redirected", "reload_off_site", "postbox_moved")
            page.wait_for_timeout(1500)
        finally:
            browser.close()
    assert asked["other"] == 0


def test_a_load_that_would_send_a_form_again_is_never_made(made_up_provider):
    base, mode, asked = made_up_provider

    def check(page, guard, raised):
        assert guard.stopped == ["reload_not_get"]
        assert isinstance(raised, site.ListStopped) and raised.guard == "reload_not_get"
        assert not isinstance(raised, site.SessionExpired)
    _reload_in_a_browser(base, "/form", check)
    assert asked["posts"] == 1


# -- the second review ---------------------------------------------------------------------

@pytest.mark.parametrize("marks, read", [
    ({"readAt": "2026-03-03T08:00:00Z", "unread": True}, False),
    ({"readAt": "2026-03-03T08:00:00Z", "isUnread": True}, False),
    ({"readAt": "2026-03-03T08:00:00Z", "isUnread": False}, True),
    # Another key that looks like a mark makes the entry unclear, and it is left.
    ({"readAt": "2026-03-03T08:00:00Z", "canRead": False}, False),
    ({"readAt": "2026-03-03T08:00:00Z", "readStatus": "UNREAD"}, False),
    ({"readAt": "2026-03-03T08:00:00Z", "seenAt": None}, False),
    ({"readAt": "2026-03-03T08:00:00Z", "isNew": True}, False),
    ({"readAt": "2026-03-03T08:00:00Z", "status": "UNREAD"}, False),
    ({"readAt": None, "canRead": True}, False),
    ({"readAt": "2026-03-03T08:00:00Z", "readOnly": True}, False),
])
def test_an_unread_flag_in_any_sense_wins_and_an_unknown_mark_means_unread(marks, read):
    body = dict(entry(1, attachments=[attachment(1)]), **marks)
    page = Page(answers=[Resp(LIST_URL, listing(body))])
    assert bool(site.list_documents(page)) is read
    assert page.context.request.gets == []


@pytest.mark.parametrize("marks", [
    {"readAt": 5}, {"isRead": True, "unread": "no"}, {"isRead": "yes"}, {"isRead": "Y"},
    {"readAt": None, "isRead": "N"}, {"readAt": "0000-00-00T00:00:00Z"},
    {"readAt": "1999-01-01T00:00:00Z"}, {"readAt": "2026-13-45T00:00:00Z"},
    {"readAt": "yesterday"}, {"readAt": "2026-03-03T25:00:00Z"},
])
def test_a_read_value_the_app_does_not_read_stops_the_list_as_read_state_unknown(marks):
    body = dict(entry(1, attachments=[attachment(1)]), **marks)
    page = Page(answers=[Resp(LIST_URL, listing(body))])
    stops(page, "read_state_unknown")
    assert page.context.request.gets == []


@pytest.mark.parametrize("extra", [
    {"flags": {"unread": True}}, {"meta": {"isRead": False}}, {"state": {"seen": None}},
    {"history": [{"readStatus": "NEW"}]},
])
def test_a_contradicting_mark_at_any_depth_leaves_the_entry(extra):
    body = dict(entry(1, attachments=[attachment(1)]), **extra)
    page = Page(answers=[Resp(LIST_URL, listing(body))])
    assert site.list_documents(page) == []
    assert site.shape_facts()["unread_mark_unclear"] == 1


def test_an_entry_with_another_mark_like_key_is_left_counted_and_never_asked_about():
    body = entry(1, readStatus="UNREAD")
    page = Page(answers=[Resp(LIST_URL, listing(body))])
    assert site.list_documents(page) == []
    assert page.context.request.gets == []
    facts = site.postbox_facts(page)
    assert facts["unread_mark_unclear"] == 1 and facts["unread"] == 0
    assert site.left_aside()["unread"] == 0 and site.left_aside()["unclear"] == 1
    assert site.shape_facts()["unread_mark_unclear"] == 1


def test_an_entry_that_carries_no_mark_stops_the_list():
    page = Page(answers=[Resp(LIST_URL, listing({"id": E[1], "createdAt": "2026-03-01"}))])
    stops(page, "read_state_unknown")


@pytest.mark.parametrize("claim, listed", [
    ({"attachmentCount": 2}, []),
    ({"hasAttachments": True}, []),
    ({"hasAttachments": False}, [1]),
    ({"attachmentCount": 0}, [1]),
])
def test_an_entry_whose_count_disagrees_with_its_attachments_is_left_and_counted(claim, listed):
    got = dict(entry(1, attachments=[attachment(n) for n in listed]), **claim)
    page = Page(answers=[Resp(LIST_URL, listing(got))])
    assert site.list_documents(page) == []
    assert page.context.request.gets == []
    assert site.shape_facts()["entries_need_own_page"] == 1


@pytest.mark.parametrize("claim", [
    {"hasMoreAttachments": True}, {"hasMoreAttachments": False}, {"attachmentsTotal": 1},
    {"attachmentPreview": True}, {"moreAttachments": None}, {"Attachment_Count": 1},
])
def test_any_other_attachment_key_leaves_the_entry(claim):
    got = dict(entry(1, attachments=[attachment(1)]), **claim)
    page = Page(answers=[Resp(LIST_URL, listing(got))])
    assert site.list_documents(page) == []
    assert site.shape_facts()["entries_with_other_attachment_keys"] == 1


@pytest.mark.parametrize("claim", [{"attachmentCount": 1}, {"hasAttachments": True}])
def test_the_two_claims_the_app_reads_that_agree_take_the_entry(claim):
    got = dict(entry(1, attachments=[attachment(1)]), **claim)
    assert len(site.list_documents(Page(answers=[Resp(LIST_URL, listing(got))]))) == 1





def test_an_unread_entry_that_states_a_count_is_never_asked_about():
    got = dict(entry(1, read=None, attachments=[]), attachmentCount=2)
    page = Page(answers=[Resp(LIST_URL, listing(got))])
    assert site.list_documents(page) == [] and page.context.request.gets == []


def _docs_app(tmp_path, monkeypatch, page, *argv):
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5}), encoding="utf-8")
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    monkeypatch.setattr(app_mod.App, "_on_its_site", lambda self: page)
    site._SHOWN_READ = None
    return app_mod.main(["--config", str(cfg), *argv])


def test_a_stale_newest_row_does_not_take_the_pilots_only_place(tmp_path, monkeypatch):
    served = {site.API_BASE + "/attachments/" + A[1]: Resp("x", PDF, kind="application/pdf"),
              site.API_BASE + "/attachments/" + A[2]: Resp("x", PDF, kind="application/pdf")}
    both = [entry(2, attachments=[attachment(2, day="2026-05-01T00:00:00Z")], subject="Mitgliedsbescheinigung"),
            entry(1, attachments=[attachment(1, day="2026-03-01T00:00:00Z")], subject="Mitgliedsbescheinigung")]
    _docs_app(tmp_path, monkeypatch, Page(answers=[served_list(*both)], served=served), "--discover")
    # The newest is unread by the next run.
    stale = [entry(2, read=None, attachments=[attachment(2, day="2026-05-01T00:00:00Z")]), both[1]]
    page = Page(answers=[served_list(*stale)], served=served)
    _docs_app(tmp_path, monkeypatch, page, "--pilot", "--max-docs", "1", "--yes")
    asked = [url for url, kw in page.context.request.gets]
    assert asked == [LIST_URL, site.API_BASE + "/attachments/" + A[1]]
    assert len(list((tmp_path / "out").rglob("*.pdf"))) == 1


def test_a_failed_document_and_a_stopped_list_write_no_id_or_value_to_a_shared_file(tmp_path, monkeypatch):
    served = {site.API_BASE + "/attachments/" + A[1]: Resp("x", b"", 500, "text/plain")}
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)], subject="Geheimer Betreff"))],
                served=served)
    _docs_app(tmp_path, monkeypatch, page, "--all", "--yes")
    page = Page(answers=[Resp(LIST_URL, {"content": [entry(2, subject="Geheimer Betreff")],
                                         "someSecretName": 1})])
    _docs_app(tmp_path, monkeypatch, page, "--diagnose")
    shared = [p for p in (tmp_path / "out").rglob("*.json")
              if p.name.startswith(("failure", "diagnose", "survey"))]
    assert shared
    for path in shared:
        text = path.read_text(encoding="utf-8")
        assert A[1] not in text and E[1] not in text and E[2] not in text
        assert "Geheimer" not in text and "someSecretName" not in text


def test_a_stopped_list_writes_the_lists_shape_as_counts_and_types_only(tmp_path, monkeypatch):
    body = {"content": [entry(1, attachments=[]), entry(2, attachments=[])], "totalElements": 2,
            "weirdUnknown": {"a": 1}, "next": "token"}
    page = Page(answers=[Resp(LIST_URL, body)])
    with pytest.raises(BaseException):
        _docs_app(tmp_path, monkeypatch, page, "--discover")
    written = [json.loads(p.read_text(encoding="utf-8"))
               for p in (tmp_path / "out").rglob("failure-*.json")]
    extra = written[0]["extra"]
    assert extra["further_page_shown"] is True
    assert extra["list_body_shape"]["key_content"] == "list"
    assert extra["list_body_shape"]["key_total_elements"] == "int"
    # Only keys this file names are named. The others are counted, with a type.
    assert extra["list_body_shape"]["other_keys"] == 2
    assert extra["list_body_shape"]["other_keys_object"] == 1 and extra["list_body_shape"]["other_keys_str"] == 1
    assert extra["list_entry_counts"]["entries"] == 2 and extra["list_entry_counts"]["read_at"] == 2
    assert extra["list_entry_types"]["read_at"] == "str"
    assert "weird" not in json.dumps(written[0]).lower() and "token" not in json.dumps(written[0])


def test_a_permission_flag_is_no_mark_and_asks_for_no_detail():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]),
                                     {"id": E[2], "createdAt": "2026-03-01", "canRead": True})])
    assert [d["id"] for d in site.list_documents(page)] == [A[1]]
    assert page.context.request.gets == []


@pytest.mark.parametrize("body", [
    {"content": [], "totalElements": 0, "cursor": "opaque"},
    {"content": [], "totalElements": 0, "meta": {"cursor": "opaque"}},
    {"content": [], "totalElements": 0, "meta": {"deep": {"a": 1}}},
    {"content": [], "totalElements": 0, "somethingNew": 1},
])
def test_a_list_with_a_key_the_app_does_not_know_is_never_called_whole(body):
    page = Page(answers=[Resp(LIST_URL, body)])
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard == "list_keys_unknown"
    assert "expected on a first run" in str(stop.value) and "failure file" in str(stop.value)





@pytest.mark.parametrize("kind", ["application/x-download", "application/force-download",
                                  "application/x-pdf-download", "weird/type", "application/pdf; x=1"])
def test_a_generic_or_unknown_type_is_asked_for_not_skipped(kind, tmp_path):
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1, kind=kind)]))],
                served={site.API_BASE + "/attachments/" + A[1]:
                        Resp("x", PDF, kind="application/x-download")})
    assert [d["id"] for d in site.list_documents(page)] == [A[1]]
    assert _download(page, tmp_path) is True


@pytest.mark.parametrize("kind", ["image/jpeg", "text/plain", "application/zip",
                                  "application/vnd.ms-excel", "application/msword",
                                  "application/vnd.oasis.opendocument.text"])
def test_only_a_type_that_is_positively_something_else_is_left(kind):
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1, kind=kind)]))])
    assert site.list_documents(page) == []
    assert site.postbox_facts(page)["other_attachments"] == 1


# -- every guard name this app can raise reaches the files that are shared ----------------

def _guard_names():
    """Every guard word in the source of this app, found from the code and
    never listed by hand, so a guard added later is tried too."""
    import ast
    names = set()
    for module in ("aok_site.py", "aok_docs.py"):
        tree = ast.parse((APP / module).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "guard" and isinstance(kw.value, ast.Constant):
                        names.add(kw.value.value)
                func = getattr(node.func, "id", "") or getattr(node.func, "attr", "")
                if func in ("_stop", "_halt") and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                    names.add(node.args[1].value)
                if func == "append" and node.args and isinstance(node.args[0], ast.Constant) \
                        and isinstance(node.args[0].value, str) and node.args[0].value.startswith("reload_"):
                    names.add(node.args[0].value)
    return sorted(n for n in names if isinstance(n, str) and n)


def test_the_guard_names_are_found():
    names = _guard_names()
    assert len(names) > 40 and {"list_keys_unknown", "reload_redirected", "download_refused"} <= set(names)


@pytest.mark.parametrize("name", _guard_names())
def test_a_guard_name_reaches_the_failure_file_and_diagnose_whole(name, tmp_path, monkeypatch):
    app = _app(tmp_path, "--diagnose")
    error = site.ListStopped("x", guard=name)
    # The failure file the run writes when a list stops.
    with pytest.raises(BaseException):
        app._stop_listing(error)
    failures = list((tmp_path / "out").rglob("failure-*.json"))
    assert failures and '"%s": true' % name in failures[0].read_text(encoding="utf-8"), name
    # Diagnose, over a page whose list stops at this guard.
    monkeypatch.setattr(site, "collect_documents", lambda *a, **k: (_ for _ in ()).throw(error))
    page = Page()
    monkeypatch.setattr(app_mod.App, "page", lambda self: page)
    app2 = _app(tmp_path, "--diagnose")
    app2.cmd_diagnose()
    written = (tmp_path / "out" / "Diagnostics" / "diagnose-documents.json").read_text(encoding="utf-8")
    assert '"%s": true' % name in written, name


@pytest.mark.parametrize("name", _guard_names())
def test_a_guard_name_that_stops_diagnose_reaches_its_file_and_its_survey(name, tmp_path, monkeypatch):
    def stops_here(self):
        raise site.ListStopped("x", guard=name)
    monkeypatch.setattr(app_mod.App, "page", stops_here)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({
        "owner": "Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "min_pdf_bytes": 100,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5}), encoding="utf-8")
    try:
        app_mod.main(["--config", str(cfg), "--diagnose"])
    except BaseException:
        pass
    folder = tmp_path / "out" / "Diagnostics"
    for stem in ("diagnose-documents", "survey-diagnose"):
        files = sorted(folder.glob(stem + "*.json"))
        assert files, stem
        assert '"%s": true' % name in files[0].read_text(encoding="utf-8"), (stem, name)


# -- the fourth review ------------------------------------------------------------------

def _with_headers(response, **headers):
    response.headers.update({k.replace("_", "-"): v for k, v in headers.items()})
    return response


@pytest.mark.parametrize("headers, guard", [
    ({"link": '<https://api.aok.de/in-and-outbox/postbox-entries?page=1>; rel="next"'},
     "further_page_shown"),
    ({"link": '<https://x/y>; rel=next'}, "further_page_shown"),
    ({"link": '<https://x/y>; rel="prev"'}, "list_not_known_whole"),
    ({"x_total_pages": "2"}, "list_not_known_whole"),
    ({"x_total_pages": "many"}, "list_not_known_whole"),
    ({"x_total_count": "9"}, "list_not_known_whole"),
    ({"x_next_cursor": "abc"}, "list_not_known_whole"),
    ({"content_range": "items 0-0/5"}, "list_not_known_whole"),
])
def test_a_paging_header_that_does_not_prove_one_page_is_not_whole(headers, guard):
    page = Page(answers=[_with_headers(served_list(entry(1, attachments=[attachment(1)])), **headers)])
    stops(page, guard)


@pytest.mark.parametrize("headers", [{"x_total_pages": "1"}, {"x_total_count": "1"},
                                     {"accept_ranges": "bytes"}, {"x_request_id": "q"}])
def test_a_header_that_proves_one_page_or_says_nothing_of_paging_is_fine(headers):
    page = Page(answers=[_with_headers(served_list(entry(1, attachments=[attachment(1)])), **headers)])
    assert len(site.list_documents(page)) == 1





@pytest.mark.parametrize("claim", [{"attachmentCount": "2"}, {"hasAttachments": "yes"},
                                   {"attachmentCount": None}, {"attachmentCount": 1.5}])
def test_an_attachment_claim_that_is_not_a_number_or_a_flag_stops(claim):
    got = dict(entry(1, attachments=[]), **claim)
    page = Page(answers=[Resp(LIST_URL, listing(got))])
    stops(page, "attachments_unrecognized")
    assert site.shape_facts()["claims_not_understood"] == 1


@pytest.mark.parametrize("paging", [
    {"totalElements": "1"}, {"totalElements": None}, {"totalElements": 1, "totalPages": "1"},
    {"totalElements": 1, "last": "true"}, {"totalElements": 1, "hasNext": 0},
    {"totalElements": 1, "number": "0"}, {"totalElements": 1, "first": "yes"},
])
def test_a_count_or_flag_of_the_list_that_is_not_plain_stops(paging):
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]), **paging)])
    stops(page, "list_keys_unknown")
    assert site.shape_facts()["list_values_not_understood"] >= 1


@pytest.mark.parametrize("extra", [{"meta": None}, {"pagination": 3}, {"paging": []},
                                   {"page": "1"}, {"data": None}])
def test_a_paging_object_or_entries_key_of_the_wrong_kind_is_not_skipped(extra):
    body = dict(listing(entry(1, attachments=[attachment(1)])), **extra)
    page = Page(answers=[Resp(LIST_URL, body)])
    with pytest.raises(site.ListStopped):
        site.list_documents(page)


def test_a_connection_that_failed_while_the_tab_loaded_again_has_its_own_message():
    guard = site._Guard(Page())
    guard.stopped.append("reload_refused")
    with pytest.raises(site.ListStopped) as stop:
        guard.confirm(PAGE_URL)
    assert stop.value.guard == "reload_refused" and not isinstance(stop.value, site.SessionExpired)
    assert "somewhere else" not in str(stop.value) and "connection" in str(stop.value)


def test_a_pdf_that_came_while_the_tab_left_is_never_saved(tmp_path):
    page = _serve(tmp_path, Resp("x", PDF, kind="application/pdf"))
    site.list_documents(page)
    real = page.context.request.get

    def get(url, **kw):
        got = real(url, **kw)
        if url != LIST_URL:
            page.url = "https://example.test/elsewhere"
        return got
    page.context.request.get = get
    stops(page, "postbox_moved", lambda p: _download(p, tmp_path))
    assert not (tmp_path / "x.pdf").exists()


@pytest.mark.parametrize("raw", [None, "", 5])
def test_an_attachment_with_no_readable_type_is_asked_for_and_counted(raw):
    item = attachment(1)
    item["contentType"] = raw
    page = Page(answers=[served_list(entry(1, attachments=[item]))])
    assert len(site.list_documents(page)) == 1
    assert site.shape_facts()["attachments_untyped"] == 1


def test_a_date_taken_from_the_entry_and_a_missing_subject_are_counted():
    item = attachment(1, day="not a day")
    page = Page(answers=[served_list(entry(1, attachments=[item]))])
    site.list_documents(page)
    facts = site.shape_facts()
    assert facts["dates_from_entry"] == 1 and facts["entries_without_subject"] == 1


# -- the fifth review ---------------------------------------------------------------------

def _fire(page, name, thing):
    for event, handler in page.listeners:
        if event == name:
            handler(thing)


class Started:
    method = "GET"

    def __init__(self, url=LIST_URL + "&folder=sent"):
        self.url = url


def test_a_list_call_that_started_and_never_answered_means_the_list_is_not_whole():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]))])
    real = page.reload

    def reload(**kw):
        real(**kw)
        _fire(page, "request", Started())
    page.reload = reload
    stops(page, "list_not_known_whole")
    assert site.shape_facts()["list_calls_pending"] == 1
    assert site.shown_read() is None


def test_a_list_call_that_answers_during_the_wait_is_one_more_list():
    other = Resp(LIST_URL + "&folder=sent", listing(entry(2, attachments=[attachment(2)])))
    late = Started(other.url)
    other.request = late
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]))])
    real, waited = page.reload, []

    def reload(**kw):
        real(**kw)
        _fire(page, "request", late)
    page.reload = reload

    def wait(ms):
        if ms == site.PENDING_STEP_MS and not waited:
            waited.append(ms)
            _fire(page, "response", other)
            _fire(page, "requestfinished", late)
    page.wait_for_timeout = wait
    stops(page, "several_lists")


def test_a_list_call_that_answered_is_not_pending():
    first = served_list(entry(1, attachments=[attachment(1)]))
    page = Page(answers=[first])
    real = page.reload

    def reload(**kw):
        _fire(page, "request", first.request)
        real(**kw)
    first.request = Started(first.url)
    real_reload = page.reload

    def reload(**kw):
        _fire(page, "request", first.request)
        real_reload(**kw)
        _fire(page, "requestfinished", first.request)
    page.reload = reload
    assert len(site.list_documents(page)) == 1


@pytest.mark.parametrize("pages", [0, -1, 2, 7])
def test_a_page_count_other_than_exactly_one_proves_nothing(pages):
    page = Page(answers=[Resp(LIST_URL, listing(entry(1, attachments=[attachment(1)]),
                                                 totalPages=pages))])
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(page)
    assert stop.value.guard in ("list_not_known_whole", "further_page_shown")


def test_exactly_one_page_proves_one_page():
    page = Page(answers=[Resp(LIST_URL, listing(entry(1, attachments=[attachment(1)]),
                                                 totalPages=1))])
    assert len(site.list_documents(page)) == 1


@pytest.mark.parametrize("headers", [{"x_has_more": "true"}, {"x_continuation_token": "abc"},
                                     {"x_more": "1"}, {"x_next_token": "z"}])
def test_more_continuation_and_token_headers_are_paging(headers):
    page = Page(answers=[_with_headers(served_list(entry(1, attachments=[attachment(1)])), **headers)])
    stops(page, "list_not_known_whole")


@pytest.mark.parametrize("kind", ["application/vnd.aok.pdf", "application/vnd.api+json",
                                  "application/vnd.something"])
def test_a_vendor_type_that_is_not_an_exact_office_type_is_asked_for(kind, tmp_path):
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1, kind=kind)]))],
                served={site.API_BASE + "/attachments/" + A[1]:
                        Resp("x", PDF, kind="application/vnd.aok.pdf")})
    assert [d["id"] for d in site.list_documents(page)] == [A[1]]
    assert _download(page, tmp_path) is True


def test_a_pdf_that_stops_short_is_never_saved(tmp_path):
    page = _serve(tmp_path, Resp("x", b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog", kind="application/pdf"))
    assert _download(page, tmp_path) is False
    assert not (tmp_path / "x.pdf").exists()


def test_a_tab_on_another_query_than_the_list_was_read_at_gets_no_pdf(tmp_path):
    page = _serve(tmp_path, Resp("x", PDF, kind="application/pdf"))
    site.list_documents(page)
    page.url = PAGE_URL + "?member=2"
    stops(page, "postbox_moved", lambda p: _download(p, tmp_path))
    assert page.context.request.gets == []
    # Back at the address it was read at, it is asked for.
    page.url = PAGE_URL
    assert _download(page, tmp_path) is True


def test_an_unfamiliar_envelope_is_remembered_before_it_stops_the_list():
    page = Page(answers=[Resp(LIST_URL, {"data": {"entries": [], "total": 0}, "Zxqv9": 1})])
    stops(page, "list_shape_unrecognized")
    shape = site.shape_facts()["list_body_shape"]
    assert shape["key_data"] == "object" and shape["key_data_entries"] == "list"
    assert shape["key_data_total"] == "int" and shape["other_keys"] == 1
    assert "zxqv" not in json.dumps(site.shape_facts()).lower()


def test_a_challenge_or_a_sign_in_is_never_reloaded_or_collected_by_diagnose(tmp_path, monkeypatch):
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]))])
    monkeypatch.setattr(site, "detect_security_challenge", lambda p: "A code is asked for.")

    def never(*a, **k):
        raise AssertionError("collected")
    monkeypatch.setattr(site, "collect_documents", never)
    with pytest.raises(SystemExit):
        # Diagnose ends with the exit that says it read nothing useful.
        _docs_app(tmp_path, monkeypatch, page, "--diagnose")
    assert page.asked == []
    info = json.loads(next((tmp_path / "out").rglob("diagnose-documents.json")).read_text(encoding="utf-8"))
    assert info["collect_skipped"] is True and info["collected"] == 0


def test_a_refusal_while_the_documents_are_taken_stops_with_its_own_reason(tmp_path, monkeypatch):
    served = {site.API_BASE + "/attachments/" + A[1]: Resp("x", b"", 429, "text/plain")}
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)], subject="Mitgliedsbescheinigung"))],
                served=served)
    with pytest.raises(BaseException):
        _docs_app(tmp_path, monkeypatch, page, "--all", "--yes")
    files = [json.loads(p.read_text(encoding="utf-8")) for p in (tmp_path / "out").rglob("failure-*.json")]
    assert files and files[-1]["extra"].get("download_rate_limit") is True
    assert "partway" not in json.dumps(files[-1]).lower()


# -- the sixth review ---------------------------------------------------------------------

def test_a_second_navigation_of_the_tab_after_the_reload_is_never_asked_for(made_up_provider):
    """The reload is the one navigation the guard lets through. A script that
    sends the tab on to a page of the same site is aborted before it is sent."""
    base, mode, asked = made_up_provider
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base + "/postfach/inbox")
            before = page.url
            mode["inbox"] = "script_same"
            with site._Guard(page) as guard:
                with pytest.raises(site.ListStopped) as stop:
                    site._reload(page, guard, before)
                assert stop.value.guard == "postbox_moved"
            page.wait_for_timeout(500)
        finally:
            browser.close()
    assert asked["anmelden"] == 0


@pytest.mark.parametrize("call", ["reload", "list"])
def test_a_challenge_is_never_reloaded_by_any_command(monkeypatch, call):
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]))])
    monkeypatch.setattr(site, "detect_security_challenge", lambda p: "Security challenge detected")
    with pytest.raises(site.ListStopped) as stop:
        if call == "reload":
            site._reload(page, site._Guard(page), PAGE_URL)
        else:
            site.list_documents(page)
    assert stop.value.guard == "challenge_shown" and page.asked == []


@pytest.mark.parametrize("extra", [{"downloadUrl": "https://api.aok.de/x?sig=1"},
                                   {"links": {"self": "x"}}, {"href": "/y"},
                                   {"meta": {"attachmentUrl": "z"}}])
def test_an_attachment_with_an_address_of_its_own_is_left_counted_and_never_asked_for(extra):
    item = dict(attachment(1), **extra)
    page = Page(answers=[served_list(entry(1, attachments=[item, attachment(2)]))])
    assert [d["id"] for d in site.list_documents(page)] == [A[2]]
    assert site.shape_facts()["attachments_with_own_address"] == 1
    assert page.context.request.gets == []


@pytest.mark.parametrize("empty", [None, "", "  ", {}, []])
def test_a_null_or_empty_address_is_no_address(empty):
    item = dict(attachment(1), downloadUrl=empty)
    page = Page(answers=[served_list(entry(1, attachments=[item]))])
    assert [d["id"] for d in site.list_documents(page)] == [A[1]]
    assert "attachments_with_own_address" not in site.shape_facts()


def test_an_address_inside_the_attachments_is_counted_and_the_entry_is_not_called_incomplete():
    item = dict(attachment(1), attachmentUrl="https://x/y")
    got = dict(entry(1, attachments=[item, attachment(2)]), attachmentCount=2)
    page = Page(answers=[Resp(LIST_URL, listing(got))])
    assert [d["id"] for d in site.list_documents(page)] == [A[2]]
    facts = site.shape_facts()
    assert facts["attachments_with_own_address"] == 1 and facts["entries_need_own_page"] == 0


@pytest.mark.parametrize("status", [401, 403])
def test_a_401_or_403_always_means_sign_in_again_even_with_a_null_address(tmp_path, status):
    item = dict(attachment(1), downloadUrl=None)
    page = Page(answers=[served_list(entry(1, attachments=[item]))],
                served={site.API_BASE + "/attachments/" + A[1]: Resp("x", b"", status, "text/plain")})
    site.list_documents(page)
    stops(page, "download_refused", lambda p: _download(p, tmp_path))


def test_a_refusal_for_an_attachment_without_an_address_of_its_own_still_stops_the_run(tmp_path):
    page = _serve(tmp_path, Resp("x", b"", 403, "text/plain"))
    stops(page, "download_refused", lambda p: _download(p, tmp_path))


def test_a_replacement_tab_at_the_same_address_never_uses_the_first_tabs_list(tmp_path):
    first = _serve(tmp_path, Resp("x", PDF, kind="application/pdf"))
    site.list_documents(first)
    other = Page(served={site.API_BASE + "/attachments/" + A[1]: Resp("x", PDF, kind="application/pdf")})
    assert other.url == first.url
    stops(other, "postbox_moved", lambda p: _download(p, tmp_path))
    assert other.context.request.gets == []


def test_every_link_collection_is_looked_at_for_a_next_relation():
    body = listing(entry(1, attachments=[attachment(1)]),
                   links=[{"rel": "self", "href": "x"}], _links={"next": {"href": "y"}})
    stops(Page(answers=[Resp(LIST_URL, body)]), "further_page_shown")


@pytest.mark.parametrize("extra, taken", [
    ({"metadata": {"attachmentCount": 2}}, False),
    ({"metadata": {"attachmentCount": 1}}, True),
    ({"meta": {"hasAttachments": False}}, False),
    ({"meta": {"hasAttachments": True}}, True),
    ({"metadata": {"hasMoreAttachments": False}}, False),
    ({"x": [{"y": {"attachmentsTotal": 1}}]}, False),
])
def test_an_attachment_claim_at_any_depth_has_to_agree_or_the_entry_is_left(extra, taken):
    got = dict(entry(1, attachments=[attachment(1)]), **extra)
    assert bool(site.list_documents(Page(answers=[Resp(LIST_URL, listing(got))]))) is taken


def test_a_key_that_is_a_first_name_or_a_month_is_never_named_in_the_failure_file():
    page = Page(answers=[Resp(LIST_URL, {"data": {"August": [], "Maria": {}}, "May": []})])
    stops(page, "list_shape_unrecognized")
    text = json.dumps(site.shape_facts()).lower()
    assert "august" not in text and "maria" not in text and "may" not in text
    shape = site.shape_facts()["list_body_shape"]
    assert shape["key_data"] == "object" and shape["other_keys_list"] == 2 and shape["other_keys_object"] == 1


def test_a_network_that_never_goes_idle_still_records_what_is_pending_and_heard():
    first = served_list(entry(1, attachments=[attachment(1)]))
    page = Page(answers=[first], idle=False)
    real = page.reload

    def reload(**kw):
        real(**kw)
        _fire(page, "request", Started())
    page.reload = reload
    stops(page, "network_not_idle")
    facts = site.shape_facts()
    assert facts["list_calls_pending"] == 1 and facts["list_answers"] == 1
    assert facts["list_body_shape"]["key_content"] == "list"


def test_unread_and_unclear_are_two_counts_with_two_messages(tmp_path, monkeypatch, capsys):
    app = _app(tmp_path, "--discover")
    page = Page(answers=[served_list(
        entry(1, read=None, attachments=[attachment(1)]),
        entry(2, attachments=[attachment(2)], status="DELIVERED"))])
    monkeypatch.setattr(app, "page", lambda: page)
    app.cmd_discover()
    assert site.left_aside()["unread"] == 1 and site.left_aside()["unclear"] == 1
    out = capsys.readouterr().out
    assert "1 document(s) shown as unread wait until you open them" in out
    assert "1 document(s) carry a mark PaperPull does not know yet" in out
    assert "will not help" in out


def test_the_readme_does_not_promise_a_pilot_of_one():
    text = (APP / "README.md").read_text(encoding="utf-8")
    assert "Pilot of\none" not in text and "Pilot of one" not in text
    assert "pilot_count\": 5" in (APP / "storage.py").read_text(encoding="utf-8")


# -- the seventh review ---------------------------------------------------------------------

class _Route:
    def __init__(self, url, frame):
        self.request = type("R", (), {
            "url": url, "method": "GET", "post_data_buffer": None, "frame": frame,
            "is_navigation_request": lambda self: True})()
        self.done = []

    def abort(self):
        self.done.append("abort")

    def fallback(self):
        self.done.append("fallback")


def test_the_one_navigation_is_the_address_asked_to_reload_whatever_order_they_come_in():
    page = Page()
    page.main_frame = object()
    guard = site._Guard(page)
    guard.expected = PAGE_URL
    sign_in = _Route("https://meine.aok.de/anmelden", page.main_frame)
    inbox = _Route(PAGE_URL, page.main_frame)
    guard._route(sign_in)
    guard._route(inbox)
    assert sign_in.done == ["abort"] and inbox.done == ["fallback"]
    assert guard.stopped == ["postbox_moved"]
    again = _Route(PAGE_URL, page.main_frame)
    guard._route(again)
    assert again.done == ["abort"]


# A real browser, and the real detector, never a stub.
def _real_page_says(html):
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(html)
            return site.detect_security_challenge(page)
        finally:
            browser.close()


@pytest.mark.parametrize("html", [
    '<h1>Anmeldung</h1><input autocomplete="one-time-code">',
    '<form><label>TAN eingeben <input type="text"></label></form>',
    '<div><div><span>Bitte SMS-Code eingeben</span><input type="number"></div></div>',
    '<div><div>Ihr Sicherheitscode:<input type="tel"></div></div>',
    '<div><div>Bestätigungscode<input type="text"></div></div>',
    '<div><div>Einmalcode<input type="text"></div></div>',
    '<input type="text" placeholder="TAN">',
])
def test_an_inline_code_prompt_is_a_challenge_by_the_real_detector(html):
    assert _real_page_says(html)


@pytest.mark.parametrize("html", [
    '<p>Instanz, Tanne, Stand</p><input type="text">',
    '<p>TAN eingeben</p>',
    '<div><div>TAN</div><input type="hidden"></div>',
    '<div><div>TAN</div><input type="text" style="display:none"></div>',
    '<h1>Ihr Postfach</h1><input type="search" placeholder="Suche">',
    '<input autocomplete="one-time-code" style="display:none">',
])
def test_a_page_with_no_code_prompt_is_no_challenge_by_the_real_detector(html):
    assert _real_page_says(html) is None


def test_a_challenge_in_a_field_stops_every_reload_in_a_real_page(monkeypatch):
    pytest.importorskip("playwright.sync_api")
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content('<label>TAN eingeben <input type="text"></label>')
            with pytest.raises(site.ListStopped) as stop:
                site._reload(page, site._Guard(page), page.url)
            assert stop.value.guard == "challenge_shown"
        finally:
            browser.close()


@pytest.mark.parametrize("links", [
    {"continuation": {"href": "?cursor=1"}}, {"cursor": "abc"}, {"prev": {"href": "x"}},
    [{"rel": "continuation", "href": "x"}], [{"rel": ["self", "last"], "href": "x"}],
    [{"href": "x"}], "x",
])
def test_a_link_relation_other_than_self_and_first_means_the_list_is_not_whole(links):
    body = listing(entry(1, attachments=[attachment(1)]), totalElements=1, links=links)
    with pytest.raises(site.ListStopped) as stop:
        site.list_documents(Page(answers=[Resp(LIST_URL, body)]))
    assert stop.value.guard in ("list_not_known_whole", "further_page_shown")


@pytest.mark.parametrize("links", [
    {"self": {"href": "x"}, "first": {"href": "y"}}, [{"rel": "self", "href": "x"}],
    {"self": {"href": "x"}, "next": None}, {"self": "x", "last": ""},
])
def test_self_and_first_and_empty_relations_are_understood(links):
    body = listing(entry(1, attachments=[attachment(1)]), totalElements=1, _links=links)
    assert len(site.list_documents(Page(answers=[Resp(LIST_URL, body)]))) == 1


def test_a_list_answer_whose_body_has_not_finished_counts_as_pending():
    first = served_list(entry(1, attachments=[attachment(1)]))
    first.request = Started(first.url)
    page = Page(answers=[first])
    real = page.reload

    def reload(**kw):
        _fire(page, "request", first.request)
        real(**kw)
    page.reload = reload
    stops(page, "list_not_known_whole")
    assert site.shape_facts()["list_calls_pending"] == 1


def test_the_timeout_handler_never_reads_a_body_that_has_not_finished(monkeypatch):
    first = served_list(entry(1, attachments=[attachment(1)]))
    first.request = Started(first.url)
    page = Page(answers=[first], idle=False)
    real = page.reload

    def reload(**kw):
        _fire(page, "request", first.request)
        real(**kw)
    page.reload = reload

    def never(*a, **k):
        raise AssertionError("a body that has not finished was read")
    monkeypatch.setattr(site.intake, "json_of", never)
    stops(page, "network_not_idle")
    assert site.shape_facts()["list_calls_pending"] == 1


@pytest.mark.parametrize("marks", [
    {"readAt": "2026-03-03T08:00:00Z", "unread": True},
    {"readAt": "2026-03-03T08:00:00Z", "isUnread": True},
    {"readAt": "2026-03-03T08:00:00Z", "isRead": False},
    {"readAt": "2026-03-03T08:00:00Z", "read": False},
])
def test_an_outright_unread_mark_is_unread_even_next_to_an_old_read_time(marks):
    body = dict(entry(1, attachments=[attachment(1)]), **marks)
    page = Page(answers=[Resp(LIST_URL, listing(body))])
    assert site.list_documents(page) == []
    assert site.left_aside()["unread"] == 1 and site.left_aside()["unclear"] == 0


def test_the_readme_says_what_a_pilot_does():
    text = " ".join((APP / "README.md").read_text(encoding="utf-8").split())
    assert "aims to save the five newest" in text and "It can save fewer" in text


# -- the eighth review ----------------------------------------------------------------------

def test_while_no_address_is_expected_every_navigation_of_the_tab_is_held():
    page = Page()
    page.main_frame = object()
    guard = site._Guard(page)
    sign_in = _Route("https://meine.aok.de/anmelden", page.main_frame)
    guard._route(sign_in)
    assert sign_in.done == ["abort"] and guard.stopped == ["postbox_moved"]
    assert site._Guard(page, PAGE_URL).expected == PAGE_URL


def test_the_list_read_installs_its_guard_with_the_address_already_set(monkeypatch):
    seen = []
    real = site._Guard

    class Spy(real):
        def __enter__(self):
            seen.append(self.expected)
            return super().__enter__()
    monkeypatch.setattr(site, "_Guard", Spy)
    site.list_documents(Page(answers=[served_list(entry(1, attachments=[attachment(1)]))]))
    assert seen == [PAGE_URL]


@pytest.mark.parametrize("html", [
    '<span id="l" style="display:none">TAN eingeben</span><input type="number" aria-labelledby="l">',
    '<h1>TAN eingeben</h1><div><div><div><p>weit weg</p></div></div></div><input type="text">',
    '<p>Bitte den Sicherheitscode nennen</p><input type="tel">',
])
def test_a_code_prompt_named_by_aria_or_anywhere_on_the_page_is_a_challenge(html):
    assert _real_page_says(html)


@pytest.mark.parametrize("html", [
    '<p>TAN eingeben</p><input type="search">',
    '<p>TAN eingeben</p><div role="search"><input type="text"></div>',
])
def test_a_search_box_alone_is_no_code_field(html):
    assert _real_page_says(html) is None


@pytest.mark.parametrize("extra", [{"downloadUri": "https://x/y"}, {"location": "/z"},
                                   {"filePath": "a/b"}, {"download": "yes"}])
def test_more_address_words_with_a_text_value_mean_an_address_of_its_own(extra):
    item = dict(attachment(1), **extra)
    page = Page(answers=[served_list(entry(1, attachments=[item, attachment(2)]))])
    assert [d["id"] for d in site.list_documents(page)] == [A[2]]
    assert site.shape_facts()["attachments_with_own_address"] == 1


@pytest.mark.parametrize("extra", [{"downloadUri": None}, {"path": 5}, {"location": ""}])
def test_those_words_without_a_text_value_are_no_address(extra):
    item = dict(attachment(1), **extra)
    assert len(site.list_documents(Page(answers=[served_list(entry(1, attachments=[item]))]))) == 1


@pytest.mark.parametrize("links", [
    [{"rel": "next", "href": None, "cursor": "abc"}], [{"rel": "prev", "href": None}],
    [{"rel": "next"}], [{"rel": ["next"], "href": ""}],
])
def test_a_link_entry_whose_relation_is_not_self_or_first_is_never_whole(links):
    body = listing(entry(1, attachments=[attachment(1)]), totalElements=1, links=links)
    with pytest.raises(site.ListStopped):
        site.list_documents(Page(answers=[Resp(LIST_URL, body)]))


def test_message_level_attachment_links_leave_the_entry():
    got = dict(entry(1, attachments=[attachment(1)]), meta={"attachmentLinks": {"next": "x"}})
    assert site.list_documents(Page(answers=[Resp(LIST_URL, listing(got))])) == []
    assert site.shape_facts()["entries_need_own_page"] == 1


def test_finished_state_is_kept_per_list_request_so_other_traffic_cannot_push_it_out():
    first = served_list(entry(1, attachments=[attachment(1)]))
    first.request = Started(first.url)
    page = Page(answers=[first])
    real = page.reload

    def reload(**kw):
        _fire(page, "request", first.request)
        real(**kw)
        _fire(page, "requestfinished", first.request)
        for _ in range(80):
            _fire(page, "requestfinished", Started("https://meine.aok.de/static/x.js"))
    page.reload = reload
    assert len(site.list_documents(page)) == 1


def test_the_timeout_handler_records_the_shape_of_every_finished_list_answer():
    one = served_list(entry(1, attachments=[attachment(1)]))
    two = Resp(LIST_URL + "&b=1", {"items": [], "total": 0})
    stalled = Started(LIST_URL + "&c=1")
    one.request, two.request = Started(one.url), Started(two.url)
    page = Page(answers=[one, two], idle=False)
    real = page.reload

    def reload(**kw):
        for r in (one.request, two.request, stalled):
            _fire(page, "request", r)
        real(**kw)
        _fire(page, "requestfinished", one.request)
        _fire(page, "requestfinished", two.request)
    page.reload = reload
    stops(page, "network_not_idle")
    facts = site.shape_facts()
    assert facts["list_body_shape"]["key_content"] == "list"
    assert facts["list_body_shape_second"]["key_items"] == "list"


@pytest.mark.parametrize("key", ["isUnread", "unread", "isRead", "read", "readAt"])
def test_each_known_mark_key_is_recorded_by_name_and_type_never_by_value(key):
    body = {"id": E[1], "createdAt": "2026-03-01", key: "N", "attachments": []}
    stops(Page(answers=[Resp(LIST_URL, listing(body))]), "read_state_unknown")
    facts = site.shape_facts()
    snake = site._snake(key)
    assert facts["list_entry_counts"][snake] == 1 and facts["list_entry_types"][snake] == "str"
    assert facts["list_entry_counts"][snake + "_str"] == 1
    assert '"N"' not in json.dumps(facts)


def test_a_message_whose_only_attachment_has_its_own_address_is_that_and_not_none(tmp_path, monkeypatch, capsys):
    app = _app(tmp_path, "--discover")
    item = dict(attachment(1), downloadUrl="https://x/y")
    page = Page(answers=[served_list(entry(1, attachments=[item]))])
    monkeypatch.setattr(app, "page", lambda: page)
    app.cmd_discover()
    facts = site.shape_facts()
    assert facts["entries_only_own_address"] == 1 and "without_attachments" not in site.postbox_facts(page)
    out = capsys.readouterr().out
    assert out.count("come with an address of their own") == 1


def test_the_readme_says_a_pilot_stops_after_ten_tries():
    text = " ".join((APP / "README.md").read_text(encoding="utf-8").split())
    assert "stops after ten tries" in text


# -- the ninth review -----------------------------------------------------------------------

@pytest.mark.parametrize("extra", [
    {"download": {"method": "GET", "endpoint": "/files/signed"}}, {"endpoint": "/files/signed"},
    {"file": {"downloadURI": "/files/signed"}}, {"downloadaddress": "/files/signed"},
    {"fileAddress": "/in-and-outbox/files/signed"}, {"fileAddress": "files/signed"},
    {"source": "https://api.aok.de/files/signed"}, {"sources": ["/files/signed"]},
    {"source": "attachments/%s?token=abc" % A[1]},
    {"fileAddress": "2026/123456"}])
def test_an_attachment_that_describes_its_own_download_is_left(extra):
    page = Page(answers=[served_list(entry(1, attachments=[dict(attachment(1), **extra), attachment(2)]))])
    assert [d["id"] for d in site.list_documents(page)] == [A[2]]
    assert site.shape_facts()["attachments_with_own_address"] == 1


@pytest.mark.parametrize("extra", [{"securityClassification": "CONFIDENTIAL"}, {"download": {}},
                                   {"downloadable": "yes"},
                                   {"recipient": {"postalAddress": "Musterweg 1"}},
                                   {"mediaType": "application/pdf; charset=x"}])
def test_a_key_that_only_holds_such_letters_is_no_address(extra):
    item = dict(attachment(1), **extra)
    assert len(site.list_documents(Page(answers=[served_list(entry(1, attachments=[item]))]))) == 1


@pytest.mark.parametrize("html", [
    "<p>" + "Brief " * 5000 + "</p><section><p>Bitte geben Sie Ihre TAN ein</p>"
    "<p><label>Bestätigungsnummer <input type='number'></label></p></section>",
    "<p>" + "Brief " * 5000 + "</p><p>Bitte geben Sie Ihre TAN ein</p><input type='text'>",
    "<h1>Wir haben Ihnen eine TAN per SMS geschickt</h1><main><form><p><label>Bestätigungsnummer "
    "<input type='text' inputmode='numeric'></label></p></form></main>",
    "<h1>Wir haben Ihnen eine TAN per SMS geschickt</h1><main><form><p>"
    + "<input type='text' pattern='[0-9]' maxlength='1'>" * 6 + "</p></form></main>",
    "<main><form><p>" + "<input type='text' maxlength='1'>" * 6 + "</p></form></main>",
    "<h1>Wir haben Ihnen eine TAN per SMS geschickt</h1><main><form><p><label>Bestätigungsnummer "
    "<input type='text' maxlength='6'></label></p></form></main>",
    r"<h1>Wir haben Ihnen eine TAN per SMS geschickt</h1><main><form><p><label>Bestätigungsnummer "
    r"<input type='text' pattern='\d{3}[.\s\-]?\d{3}'></label></p></form></main>",
    r"<h1>Wir haben Ihnen eine TAN per SMS geschickt</h1><main><form><p><label>Bestätigungsnummer "
    r"<input type='text' pattern='\d{2}[.\s\-]?\d{4}'></label></p></form></main>",
])
def test_a_code_prompt_after_a_long_inbox_is_still_a_challenge(html):
    assert _real_page_says(html)


@pytest.mark.parametrize("field", [
    '<input type="text" placeholder="Nachrichten suchen">',
    '<label>Von <input type="text" maxlength="10"></label>',
    '<label>Suche <input type="text"></label>', '<input type="text" name="filter">',
    '<input type="text" placeholder="Notiz">'])
def test_a_message_about_a_tan_beside_a_text_field_is_no_challenge(field):
    assert _real_page_says("<main><div>" + field + "</div></main><ul><li>Informationen zu Ihrer TAN</li></ul>") is None


def test_a_late_list_call_still_leaves_the_shape_of_the_one_that_came():
    first = served_list(entry(1, attachments=[attachment(1)]))
    page = Page(answers=[first])
    real = page.reload

    def reload(**kw):
        real(**kw)
        _fire(page, "request", Started())
    page.reload = reload
    stops(page, "list_not_known_whole")
    facts = site.shape_facts()
    assert facts["list_calls_pending"] == 1 and facts["list_body_shape"]["key_content"] == "list"


def test_a_refused_list_answer_is_named_by_its_status_when_a_retry_still_waits():
    page = Page(answers=[Resp(LIST_URL, {}, status=403)])
    real = page.reload

    def reload(**kw):
        real(**kw)
        _fire(page, "request", Started())
    page.reload = reload
    stops(page, "list_not_known_whole")
    facts = site.shape_facts()
    assert facts["list_calls_pending"] == 1 and facts["list_status"] == 403


def test_the_first_refusal_is_kept_and_a_partial_answer_keeps_its_shape():
    part = Resp(LIST_URL, listing(entry(1, attachments=[attachment(1)])), status=206)
    site._facts.clear()
    page = Page()
    site._remember_finished(page, [Resp(LIST_URL, {}, status=403), Resp(LIST_URL, {}, status=503)])
    assert site.shape_facts()["list_status"] == 403
    site._facts.clear()
    site._remember_finished(page, [part])
    facts = site.shape_facts()
    assert facts["list_status"] == 206 and facts["list_body_shape"]["key_content"] == "list"


def test_a_partial_answer_never_hides_a_refusal():
    part = Resp(LIST_URL, listing(entry(1, attachments=[attachment(1)])), status=206)
    site._facts.clear()
    site._remember_finished(Page(), [part, Resp(LIST_URL, {}, status=403), Resp(LIST_URL, {}, status=503)])
    facts = site.shape_facts()
    assert facts["list_status"] == 403 and facts["list_body_shape"]["key_content"] == "list"


def test_a_settled_partial_answer_stops_and_keeps_its_shape():
    body = listing(entry(1, attachments=[attachment(1)]))
    stops(Page(answers=[Resp(LIST_URL, body, status=206)]), "list_not_json")
    facts = site.shape_facts()
    assert facts["list_status"] == 206 and facts["list_body_shape"]["key_content"] == "list"


def test_a_refusal_is_told_before_a_partial_answer_when_both_came():
    body = listing(entry(1, attachments=[attachment(1)]))
    with pytest.raises(site.SessionExpired):
        site.list_documents(Page(answers=[Resp(LIST_URL, body, status=206), Resp(LIST_URL, {}, status=403)]))
    assert site.shape_facts()["list_body_shape"]["key_content"] == "list"


# -- the guard never answers for the site ---------------------------------------------------

@pytest.mark.parametrize("event, sent, stopped", [
    ({"frameId": "main", "responseStatusCode": 200}, "Fetch.continueRequest", []),
    ({"frameId": "main", "responseStatusCode": 302}, "Fetch.failRequest", ["reload_redirected"]),
    ({"frameId": "main", "responseErrorReason": "Failed"}, "Fetch.continueRequest", ["reload_refused"]),
    ({"frameId": "inner", "responseStatusCode": 302}, "Fetch.continueRequest", []),
])
def test_an_answer_goes_to_the_browser_as_it_came_or_is_aborted(event, sent, stopped):
    guard = site._Guard(Page(), PAGE_URL)
    with guard:
        guard._answered(dict(event, requestId="r1"))
        assert guard._session.sent[-1][0] == sent and guard.stopped == stopped
    assert guard._session.sent[-1][0] == "detach"


def test_a_tab_that_cannot_be_held_is_not_loaded_again():
    page = Page()

    def none(page):
        raise RuntimeError("no session")
    page.context.new_cdp_session = none
    stops(page, "reload_blocked")
    assert page.asked == []


def test_a_redirect_is_named_and_the_page_is_asked_once(made_up_provider):
    base, mode, asked = made_up_provider

    def check(page, guard, raised):
        assert guard.stopped[0] == "reload_redirected" and raised.guard == "reload_redirected"
    real = site._Guard.__enter__

    def enter(self):
        mode["inbox"] = "redirect"
        return real(self)
    site._Guard.__enter__ = enter
    try:
        _reload_in_a_browser(base, "/postfach/inbox", check)
    finally:
        site._Guard.__enter__ = real
    assert asked["gets"] == 2 and asked["other"] == 0


def test_a_redirect_that_comes_after_the_run_gave_up_is_never_followed(made_up_provider):
    base, mode, asked = made_up_provider
    pytest.importorskip("playwright.sync_api")
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(base + "/postfach/inbox")
            mode["inbox"] = "slow"
            with site._Guard(page, page.url):
                with pytest.raises(Exception):
                    page.reload(timeout=500)
            page.wait_for_timeout(3500)
            assert page.url.startswith(base)
        finally:
            browser.close()
    assert asked["gets"] == 2 and asked["other"] == 0


# -- the parameters of a list call, shown by the answer (#303) ---------------------------

def _paged(entries=(), **more):
    body = {"content": list(entries), "size": 10, "number": 0, "totalPages": 1,
            "totalElements": len(entries)}
    body.update(more)
    return body


def _issue_303_page(number, entries, *, pages=3, total=21, size=10):
    return {"content": entries, "pageSize": size, "pageNumber": number,
            "totalPages": pages, "totalElements": total}


def _issue_303_entries(start, count):
    return [dict(entry(1, attachments=[]), id=f"{n:08x}-aaaa-4bbb-8ccc-{n:012x}")
            for n in range(start, start + count)]


@pytest.mark.parametrize("query", [
    "pageSize=%31%30&PageNumber={number}&order=desc",
    "sort=createdAt%2Cdesc&page={number}",
])
def test_issue_303_reads_all_pages_and_carries_other_query_fields_unchanged(query, monkeypatch):
    urls = [LIST_URL.split("?")[0] + "?" + query.format(number=n) for n in range(3)]
    first = _issue_303_entries(100, 9) + [entry(1, attachments=[attachment(1)])]
    second = _issue_303_entries(200, 8) + [entry(2, attachments=[attachment(2)]),
                                          entry(3, read=None, attachments=[attachment(3)])]
    bodies = [_issue_303_page(n, entries) for n, entries in
              enumerate([first, second, [entry(4, attachments=[attachment(4)])]])]
    page = Page(answers=[Resp(urls[0], bodies[0])])
    get = page.context.request.get
    replies = []

    def read_page(url, **kwargs):
        response = Resp(url, bodies[urls.index(url)])
        replies.append(response)
        page.context.request.served[url] = response
        return get(url, **kwargs)

    monkeypatch.setattr(page.context.request, "get", read_page)
    assert [row["id"] for row in site.list_documents(page)] == [A[1], A[2], A[4]]
    assert site.left_aside()["unread"] == 1
    assert [(url, kw["max_redirects"]) for url, kw in page.context.request.gets] == [
        (url, 0) for url in urls[1:] + urls]
    assert all(answer.disposed for answer in replies)


@pytest.mark.parametrize("problem, guard", [
    ("missing", "list_not_json"), ("redirect", "list_not_json"), ("refused", "list_refused"),
    ("timeout", "list_unreadable"), ("repeated", "list_not_known_whole"),
    ("changed_total", "list_not_known_whole"),
    ("truncated", "list_total_wrong"), ("duplicate", "entry_id_shared"),
    ("headers", "list_not_known_whole"),
])
def test_issue_303_stops_before_any_documents_when_a_page_cannot_be_had(
        problem, guard, tmp_path, monkeypatch):
    first_url = LIST_URL.replace("size=50", "size=10&page=0")
    next_url = first_url[:-1] + "1"
    first = _issue_303_page(0, _issue_303_entries(100, 9) +
                            [entry(1, attachments=[attachment(1)])])
    replies = {
        "missing": None,
        "redirect": _with_headers(Resp(next_url, status=302), location="https://example.test/"),
        "refused": Resp(next_url, status=403),
        "timeout": RuntimeError("Private reply"),
        "repeated": Resp(next_url, first),
        "changed_total": Resp(next_url, _issue_303_page(1, _issue_303_entries(200, 10), total=22)),
        "truncated": Resp(next_url, _issue_303_page(1, _issue_303_entries(200, 9))),
        "duplicate": Resp(next_url, _issue_303_page(1, first["content"])),
        "headers": _with_headers(Resp(next_url, _issue_303_page(1, _issue_303_entries(200, 10))),
                                 x_total_pages="1"),
    }
    reply = replies[problem]
    page = Page(answers=[Resp(first_url, first)], served={next_url: reply})

    with pytest.raises(SystemExit):
        _docs_app(tmp_path, monkeypatch, page, "--all", "--yes")
    report, written = the_failure_file(tmp_path)
    assert report["extra"][guard] is True
    assert "Private reply" not in written and A[1] not in written
    assert [url for url, _ in page.context.request.gets] == [next_url]
    assert site.shown_read() is None
    assert not list((tmp_path / "out").rglob("*.pdf"))
    if isinstance(reply, Resp):
        assert reply.disposed


@pytest.mark.parametrize("pages, total", [(1, 10), (3, 21)])
def test_issue_303_reports_the_query_shape_when_no_page_field_is_identified(
        pages, total, tmp_path, monkeypatch):
    url = LIST_URL.replace("size=50", "size=10&exampleMode=inbox&sort=createdAt%5Bdesc%5D")
    first = _issue_303_page(0, _issue_303_entries(100, 10), pages=pages, total=total)
    page = Page(answers=[Resp(url, first)])

    with pytest.raises(SystemExit):
        _docs_app(tmp_path, monkeypatch, page, "--all", "--yes")
    report, written = the_failure_file(tmp_path)
    assert report["extra"]["list_query_unknown"] is True
    assert report["extra"]["list_pages"] == pages
    assert report["extra"]["query_fields"] == [
        {"entry": site.NAMED_QUERY_PARAMS.index("size") + 1, "kind": "number", "size": True},
        {"entry": 0, "kind": "word", "postbox_words": 1},
        {"entry": 44, "kind": "other",
         "sort_shape": {"fields": 1, "directions": 1, "other_words": 0, "brackets": 2}},
    ]
    assert "exampleMode" not in written and "createdAt" not in written
    assert not page.context.request.gets


@pytest.mark.parametrize("query", ["page=0&filter=anything", "page=0&continuationToken=opaque",
                                   "page=0&pageNumber=0"])
def test_issue_303_does_not_page_a_filtered_or_ambiguous_list(query):
    url = LIST_URL.split("?")[0] + "?" + query
    page = Page(answers=[Resp(url, _issue_303_page(0, _issue_303_entries(100, 10)))])
    with pytest.raises(site.ListStopped):
        site.list_documents(page)
    assert not page.context.request.gets


def test_issue_303_reports_more_about_a_two_page_query_without_replaying_it(tmp_path, monkeypatch):
    url = LIST_URL.replace("size=50", "mockMailbox=postfach&page=0&sort=createdAt%5Basc%5D")
    first = _issue_303_page(0, _issue_303_entries(100, 10), pages=2, total=13)
    page = Page(answers=[Resp(url, first)])

    with pytest.raises(SystemExit):
        _docs_app(tmp_path, monkeypatch, page, "--all", "--yes")
    report, written = the_failure_file(tmp_path)
    extra = report["extra"]
    assert extra["list_query_unknown"] is True
    assert extra["list_pages"] == 2 and extra["entries"] == 10
    assert extra["query_fields"] == [
        {"entry": 0, "kind": "word", "postbox_words": 1},
        {"entry": site.NAMED_QUERY_PARAMS.index("page") + 1, "kind": "number", "page": True},
        {"entry": site.NAMED_QUERY_PARAMS.index("sort") + 1, "kind": "other",
         "sort_shape": {"fields": 1, "directions": 1, "other_words": 0, "brackets": 2}},
    ]
    assert extra["query_named"] == extra["query_fields"][2:]
    assert "mockMailbox" not in written and "createdAt[asc]" not in written
    assert not page.context.request.gets and site.shown_read() is None


@pytest.mark.parametrize("box, sort", [
    ("inbox", "createdAt%7Cdesc"), ("postfach", "readAt%3B%20ASC"), ("INBOX", "createdat%2F%2Fasc")])
def test_issue_303_reads_a_two_page_list_that_names_the_postfach_and_a_sort(box, sort):
    """The query the tester's failure file showed in kinds only, made up again."""
    urls = [LIST_URL.split("?")[0] + f"?mockMailbox={box}&page={n}&sort={sort}" for n in range(2)]
    first = _issue_303_page(0, _issue_303_entries(100, 9) + [entry(1, attachments=[attachment(1)])],
                            pages=2, total=11)
    second = _issue_303_page(1, [entry(2, attachments=[attachment(2)])], pages=2, total=11)
    page = Page(answers=[Resp(urls[0], first)],
                served={urls[0]: Resp(urls[0], first), urls[1]: Resp(urls[1], second)})
    assert [row["id"] for row in site.list_documents(page)] == [A[1], A[2]]
    # Each page is read, then both again, with the other fields as AOK sent them.
    assert [url for url, _ in page.context.request.gets] == [urls[1], *urls]


@pytest.mark.parametrize("name, value, explained", [
    ("mockmailbox", "inbox", True), ("mockmailbox", "Postfach", True),
    ("mockmailbox", "outbox", False), ("mockmailbox", "inbox2", False),
    ("mockmailbox", "inbox,sent", False), ("mockmailbox", "", False),
    ("status", "inbox", False), ("folder", "inbox", False), ("filter", "postfach", False),
    ("size", "inbox", False), ("perpage", "inbox", False), ("skip", "inbox", False),
    ("sort", "createdAt|desc", True), ("sort", "READAT; asc", True),
    ("sort", "createdAt||||desc", False), ("sort", "createdAt[desc]", False),
    ("sort", "createdAt(desc", False), ("sort", "createdAt|desc|readAt", False),
    ("sort", "createdAt|x|desc", False), ("sort", "subject|desc", False),
    ("sort", "desc|createdAt", False), ("sort", "createdAt|down", False),
    ("sort", "|createdAt|desc", False), ("filter", "createdAt|desc", False),
    ("orderby", "createdAt|desc", False), ("mockmailbox", "createdAt|desc", False)])
def test_issue_303_only_the_postfachs_word_and_one_plain_sort_are_explained(name, value, explained):
    assert site._explained(name, value) is explained


def test_run_all_stops_when_the_postfach_shifts_between_pages(tmp_path, monkeypatch):
    first_url = LIST_URL.replace("size=50", "page=0")
    next_url = first_url[:-1] + "1"
    a, b, c, d, e = [entry(n, attachments=[attachment(n)]) for n in range(1, 6)]
    first = _issue_303_page(0, [a, b], pages=2, total=4, size=2)
    # A leaves and E arrives before the next request, so C is skipped.
    shifted_first = _issue_303_page(0, [b, c], pages=2, total=4, size=2)
    shifted_next = _issue_303_page(1, [d, e], pages=2, total=4, size=2)
    served = {first_url: Resp(first_url, shifted_first), next_url: Resp(next_url, shifted_next)}
    served.update({site.API_BASE + "/attachments/" + A[n]: Resp("x", PDF, kind="application/pdf")
                   for n in range(1, 6)})
    page = Page(answers=[Resp(first_url, first)], served=served)

    with pytest.raises(SystemExit):
        _docs_app(tmp_path, monkeypatch, page, "--all", "--yes")
    report, written = the_failure_file(tmp_path)
    assert report["extra"]["list_changed"] is True
    assert all(ident not in written for ident in (*E.values(), *A.values()))
    assert [url for url, _ in page.context.request.gets] == [next_url, first_url]
    assert site.shown_read() is None
    assert not list((tmp_path / "out").rglob("*.pdf"))


@pytest.mark.parametrize("source", [0, 1])
def test_run_all_stops_when_a_verified_page_becomes_unread(source, tmp_path, monkeypatch):
    base = LIST_URL.replace("size=50", "page=0")
    urls = [base[:-1] + str(n) for n in range(3)]
    entries = _issue_303_entries(100, 3)
    entries[source] = entry(1, attachments=[attachment(1)])
    bodies = [_issue_303_page(n, [item], total=3, size=1)
              for n, item in enumerate(entries)]
    pdf_url = site.API_BASE + "/attachments/" + A[1]
    served = {url: Resp(url, body) for url, body in zip(urls, bodies)}
    served[pdf_url] = Resp(pdf_url, PDF, kind="application/pdf")
    page = Page(answers=[Resp(urls[0], bodies[0])], served=served)
    get = page.context.request.get

    def mark_unread(url, **kwargs):
        response = get(url, **kwargs)
        # Another session marks the message unread as verification reaches the last page.
        if len(page.context.request.gets) == 5:
            changed = dict(bodies[source], content=[dict(entries[source], readAt=None)])
            served[urls[source]] = Resp(urls[source], changed)
        return response

    monkeypatch.setattr(page.context.request, "get", mark_unread)
    with pytest.raises(SystemExit):
        _docs_app(tmp_path, monkeypatch, page, "--all", "--yes")
    report, written = the_failure_file(tmp_path)
    assert report["extra"]["list_changed"] is True
    assert A[1] not in written and E[1] not in written
    assert [url for url, _ in page.context.request.gets] == urls[1:] + urls + [urls[source]]
    assert site.shown_read() is None
    assert not list((tmp_path / "out").rglob("*.pdf"))


def test_a_paged_attachment_is_downloaded_after_its_source_page_is_checked(tmp_path):
    first_url = LIST_URL.replace("size=50", "page=0")
    next_url = first_url[:-1] + "1"
    first = _issue_303_page(0, _issue_303_entries(100, 1), pages=2, total=2, size=1)
    next_ = _issue_303_page(1, [entry(1, attachments=[attachment(1)])], pages=2, total=2, size=1)
    pdf_url = site.API_BASE + "/attachments/" + A[1]
    page = Page(answers=[Resp(first_url, first)], served={
        first_url: Resp(first_url, first), next_url: Resp(next_url, next_),
        pdf_url: Resp(pdf_url, PDF, kind="application/pdf"),
    })

    row, = site.list_documents(page)
    out = tmp_path / "attachment.pdf"
    assert site.download_document(page, row["title"], row["date"], out, document_id=row["id"])
    assert [url for url, _ in page.context.request.gets] == [
        next_url, first_url, next_url, next_url, pdf_url,
    ]
    assert out.read_bytes() == PDF


def test_a_single_page_can_return_the_same_messages_in_a_different_order(tmp_path):
    first = entry(1, attachments=[attachment(1)])
    second = entry(2, read=None, attachments=[attachment(2)])
    pdf_url = site.API_BASE + "/attachments/" + A[1]
    page = Page(answers=[served_list(first, second)], served={
        LIST_URL: served_list(second, first),
        pdf_url: Resp(pdf_url, PDF, kind="application/pdf"),
    })

    row, = site.list_documents(page)
    assert _download(page, tmp_path, row["id"]) is True
    assert [url for url, _ in page.context.request.gets] == [LIST_URL, pdf_url]
    assert (tmp_path / "x.pdf").read_bytes() == PDF


@pytest.mark.parametrize("kind", ["identical", "changed", "slow", "reordered", "unfinished"])
def test_a_tab_refresh_during_the_single_page_check(tmp_path, monkeypatch, kind):
    first = entry(1, attachments=[attachment(1)])
    second = entry(2, read=None, attachments=[attachment(2)])
    pdf_url = site.API_BASE + "/attachments/" + A[1]
    page = Page(answers=[served_list(first, second)], served={
        pdf_url: Resp(pdf_url, PDF, kind="application/pdf"),
    })
    site.list_documents(page)
    get = page.context.request.get
    messages = [first, second]
    if kind == "changed":
        messages[0] = dict(first, readAt=None)
    if kind == "reordered":
        messages.reverse()
    answer = served_list(*messages)
    answer.request = Started(answer.url)
    body = answer.body
    waited, reads = [], []

    def read_body():
        reads.append(sum(waited))
        return body()

    def refresh(url, **kwargs):
        if url == LIST_URL:
            _fire(page, "request", answer.request)
            _fire(page, "response", answer)
            if kind not in ("slow", "unfinished"):
                _fire(page, "requestfinished", answer.request)
        return get(url, **kwargs)

    def wait(ms):
        waited.append(ms)
        assert sum(waited) <= site.PENDING_WAIT_MS
        if kind == "slow":
            _fire(page, "requestfinished", answer.request)

    monkeypatch.setattr(answer, "body", read_body)
    monkeypatch.setattr(page.context.request, "get", refresh)
    monkeypatch.setattr(page, "wait_for_timeout", wait)
    out = tmp_path / "x.pdf"
    if kind in ("changed", "unfinished"):
        stops(page, "several_lists", lambda p: _download(p, tmp_path))
        assert [url for url, _ in page.context.request.gets] == [LIST_URL]
        assert not out.exists()
    else:
        assert _download(page, tmp_path) is True
        assert [url for url, _ in page.context.request.gets] == [LIST_URL, pdf_url]
        assert out.read_bytes() == PDF
    if kind == "unfinished":
        assert sum(waited) == site.PENDING_WAIT_MS and not reads
    if kind == "slow":
        assert reads == [site.PENDING_STEP_MS]


def test_a_single_page_is_checked_again_before_each_pdf(tmp_path):
    first = entry(1, attachments=[attachment(1)])
    second = entry(2, attachments=[attachment(2)])
    first_url, second_url = [site.API_BASE + "/attachments/" + A[n] for n in (1, 2)]
    page = Page(answers=[served_list(first, second)], served={
        LIST_URL: served_list(first, second),
        first_url: Resp(first_url, PDF, kind="application/pdf"),
        second_url: Resp(second_url, PDF, kind="application/pdf"),
    })

    first_row, second_row = site.list_documents(page)
    assert _download(page, tmp_path, first_row["id"])
    page.context.request.served[LIST_URL] = served_list(first, dict(second, readAt=None))
    other = tmp_path / "second"
    other.mkdir()
    stops(page, "list_changed", lambda p: _download(p, other, second_row["id"]))
    assert [url for url, _ in page.context.request.gets] == [LIST_URL, first_url, LIST_URL]
    assert (tmp_path / "x.pdf").read_bytes() == PDF
    assert not (other / "x.pdf").exists()
    assert site.shown_read() is None


@pytest.mark.parametrize("query", ["scope=sent", "exampleMode=%6Futbox", "status=inbox",
                                   "sort=createdAt%5Bdesc%5D"])
def test_a_numbered_list_with_an_unexplained_parameter_is_never_replayed(query):
    first_url = LIST_URL.replace("size=50", "page=0&" + query)
    next_url = first_url.replace("page=0", "page=1")
    first = _issue_303_page(0, _issue_303_entries(100, 10), pages=2, total=11)
    later = _issue_303_page(1, [entry(1, attachments=[attachment(1)])], pages=2, total=11)
    page = Page(answers=[Resp(first_url, first)], served={next_url: Resp(next_url, later)})

    stops(page, "list_query_unknown")
    assert not page.context.request.gets


def test_a_read_mark_that_changes_type_on_a_later_page_stops_the_list(monkeypatch):
    first_url = LIST_URL.replace("size=50", "page=0")
    next_url = first_url[:-1] + "1"
    first = _issue_303_page(0, _issue_303_entries(100, 10), pages=2, total=11)
    read = entry(1, read="2026-03-03", isRead=True, attachments=[attachment(1)])
    later = _issue_303_page(1, [read], pages=2, total=11)
    changed = _issue_303_page(1, [dict(read, isRead=1)], pages=2, total=11)
    page = Page(answers=[Resp(first_url, first)],
                served={first_url: Resp(first_url, first), next_url: Resp(next_url, later)})
    get = page.context.request.get

    def read_page(url, **kwargs):
        response = get(url, **kwargs)
        if url == next_url:
            page.context.request.served[url] = Resp(next_url, changed)
        return response

    monkeypatch.setattr(page.context.request, "get", read_page)
    stops(page, "list_changed")
    assert site.shown_read() is None


@pytest.mark.parametrize("opens_on", [1, 3], ids=["collection", "verification"])
def test_a_dialog_that_opens_during_the_last_get_stops_the_list(opens_on, monkeypatch):
    first_url = LIST_URL.replace("size=50", "page=0")
    next_url = first_url[:-1] + "1"
    first = _issue_303_page(0, _issue_303_entries(100, 10), pages=2, total=11)
    later = _issue_303_page(1, [entry(1, attachments=[attachment(1)])], pages=2, total=11)
    page = Page(answers=[Resp(first_url, first)],
                served={first_url: Resp(first_url, first), next_url: Resp(next_url, later)})
    get = page.context.request.get

    def opens_dialog(url, **kwargs):
        response = get(url, **kwargs)
        if len(page.context.request.gets) == opens_on:
            page.dialog = True
        return response

    monkeypatch.setattr(page.context.request, "get", opens_dialog)
    stops(page, "dialog_shown")
    assert [url for url, _ in page.context.request.gets] == [next_url, first_url, next_url][:opens_on]
    assert site.shown_read() is None
    assert page.asked == [("reload", "domcontentloaded")]


def test_a_dialog_in_a_frame_that_opens_during_the_last_get_stops_the_list():
    from types import SimpleNamespace

    first_url = LIST_URL.replace("size=50", "page=0")
    next_url = first_url[:-1] + "1"
    first = _issue_303_page(0, _issue_303_entries(100, 10), pages=2, total=11)
    later = _issue_303_page(1, [entry(1, attachments=[attachment(1)])], pages=2, total=11)
    page = Page(answers=[Resp(first_url, first)],
                served={first_url: Resp(first_url, first), next_url: Resp(next_url, later)})
    frame = SimpleNamespace(evaluate=lambda js: len(page.context.request.gets) == 3,
                            frame_element=lambda: SimpleNamespace(is_visible=lambda: True),
                            parent_frame=page.main_frame)
    page.frames.append(frame)

    stops(page, "dialog_shown")
    assert [url for url, _ in page.context.request.gets] == [next_url, first_url, next_url]
    assert site.shown_read() is None
    assert page.asked == [("reload", "domcontentloaded")]


def test_numbered_list_requests_share_a_deadline(monkeypatch, caplog):
    first_url = LIST_URL.replace("size=50", "page=0")
    urls = [first_url[:-1] + str(n) for n in range(3)]
    bodies = [_issue_303_page(n, _issue_303_entries(100 + 10 * n, count))
              for n, count in enumerate((10, 10, 1))]
    page = Page(answers=[Resp(first_url, bodies[0])],
                served={url: Resp(url, body) for url, body in zip(urls, bodies)})
    get = page.context.request.get
    now = 0.0

    def slow_get(url, **kwargs):
        nonlocal now
        now += 0.75
        return get(url, **kwargs)

    monkeypatch.setattr(page.context.request, "get", slow_get)
    monkeypatch.setattr(site, "monotonic", lambda: now, raising=False)
    monkeypatch.setattr(site, "PAGING_SECONDS", 1, raising=False)
    with caplog.at_level("INFO", logger=site.log.name):
        stops(page, "list_paging_timeout")
    assert page.context.request.gets == [(urls[1], {"max_redirects": 0, "timeout": 1000}),
                                         (urls[2], {"max_redirects": 0, "timeout": 250})]
    assert "Reading the AOK Postfach pages" in caplog.text
    assert site.shown_read() is None


@pytest.mark.parametrize("query", ["maxResults=10", "per-page=10", "rows=10", "take=10", "count=10",
                                   "max=10", "limit=10&count=10", "filter=10"])
def test_a_name_that_could_cap_the_list_is_never_taken_though_its_value_is_the_answers_size(query):
    # A value equal to the answer's page size proves nothing of what a name does,
    # since count or max could cap the list before it is counted (#303).
    url = "https://api.aok.de/in-and-outbox/postbox-entries?" + query
    stops(Page(answers=[Resp(url, _paged())]), "list_query_unknown")


@pytest.mark.parametrize("value", ["%C2%B2", "%C2%B9", "%D9%A3", "%EF%BC%91"])
@pytest.mark.parametrize("name", ["size", "q", "Zk9x", "page", "limit"])
def test_a_digit_that_is_not_an_ascii_digit_stops_the_list_and_never_crashes(name, value):
    url = "https://api.aok.de/in-and-outbox/postbox-entries?%s=%s" % (name, value)
    stops(Page(answers=[Resp(url, _paged())]), "list_query_unknown")
    assert "number" not in repr(site.shape_facts().get("query_named", []))


def test_a_failure_in_telling_the_parameters_never_takes_the_place_of_the_stop(monkeypatch):
    def broken(*a, **k):
        raise ValueError("boom")
    monkeypatch.setattr(site, "_unexplained_names", broken)
    url = "https://api.aok.de/in-and-outbox/postbox-entries?filter=x"
    stops(Page(answers=[Resp(url, _paged())]), "list_query_unknown")
    assert site.shape_facts()["query_named"] == []


def test_a_paging_header_with_a_superscript_digit_stops_and_never_crashes():
    answer = Resp(LIST_URL, listing())
    answer.headers["x-total-count"] = "\u00b2"
    stops(Page(answers=[answer]), "list_not_known_whole")


def test_a_name_given_twice_is_recorded_each_time():
    url = "https://api.aok.de/in-and-outbox/postbox-entries?filter=red&filter=10&size=10"
    stops(Page(answers=[Resp(url, _paged())]), "list_query_unknown")
    facts = site.shape_facts()
    place = site.NAMED_QUERY_PARAMS.index("filter") + 1
    assert facts["query_unexplained"] == 2
    assert facts["query_named"] == [{"entry": place, "kind": "word"},
                                    {"entry": place, "kind": "number", "size": True}]


def test_the_failure_file_says_a_value_is_the_answers_own_size_or_page_without_the_value():
    url = ("https://api.aok.de/in-and-outbox/postbox-entries?filter=10&Zk9x=0&pageNumber=3"
           "&q=hello&size=10")
    stops(Page(answers=[Resp(url, _paged(number=3))]), "list_query_unknown")
    facts = site.shape_facts()
    assert facts["query_named"] == [
        {"entry": site.NAMED_QUERY_PARAMS.index("filter") + 1, "kind": "number", "size": True},
        {"entry": 0, "kind": "number"},
        {"entry": site.NAMED_QUERY_PARAMS.index("pagenumber") + 1, "kind": "number",
         "page": True},
        {"entry": site.NAMED_QUERY_PARAMS.index("q") + 1, "kind": "word"}]
    assert "hello" not in repr(facts) and "Zk9x" not in repr(facts)


def test_a_tab_that_stays_elsewhere_stops_with_the_page_it_was_on_in_counts_only():
    page = Page("https://meine.aok.de/mein/profil/daten?x=1", answers=[served_list()])
    stops(page, "postbox_not_open")
    facts = site.shape_facts()
    assert facts == {"tab_path_segments": 3, "tab_ends_in_inbox": False, "tab_has_a_query": True,
                     "tab_postbox_route_counts": {"path": 0, "query": 0, "fragment": 0}}
    assert not page.asked
    assert "profil" not in repr(facts)


def test_a_tab_that_is_not_the_postfach_stops_at_once_and_is_never_waited_for():
    class Waits(Page):
        def wait_for_timeout(self, ms):
            raise AssertionError("waited")

    page = Waits("https://meine.aok.de/mein/profil", answers=[served_list()])
    stops(page, "postbox_not_open")
    assert "wait until the Postfach shows" in str(site._NOT_OPEN) and not page.asked


def test_the_failure_file_of_a_tab_that_stayed_away_says_the_address_in_counts_as_written(
        tmp_path, monkeypatch):
    app = _app(tmp_path, "--discover")
    page = Page("https://meine.aok.de/mein/profil/daten?x=1", answers=[served_list()])
    monkeypatch.setattr(app, "page", lambda: page)
    with pytest.raises(SystemExit):
        app.cmd_discover(quiet=True)
    report, text = the_failure_file(tmp_path)
    assert report["extra"]["postbox_not_open"] is True
    assert report["extra"]["tab_path_segments"] == 3
    assert report["extra"]["tab_ends_in_inbox"] is False
    assert "profil" not in text


@pytest.mark.parametrize("suffix, segments, has_query, parts, headings", [
    ("/?view=%2Fmade-up-route%2Fpostfach", 0, True, (0, 1, 0), 0),
    ("/postfach", 1, False, (1, 0, 0), 1),
    ("/made-up-shell#/postfach/inbox", 1, False, (0, 0, 2), 1),
], ids=["root-with-query", "one-path-part", "one-path-part-with-fragment"])
def test_issue_303_reports_postfach_hints_for_a_tab_it_will_not_reload(
        suffix, segments, has_query, parts, headings, tmp_path, monkeypatch):
    from types import SimpleNamespace

    page = Page(site.BASE + suffix, answers=[served_list()])

    def get_by_role(role, *, name):
        assert role == "heading" and name.fullmatch("Postfach")
        return SimpleNamespace(count=lambda: headings)

    monkeypatch.setattr(page, "get_by_role", get_by_role, raising=False)
    with pytest.raises(SystemExit):
        _docs_app(tmp_path, monkeypatch, page, "--all", "--yes")
    report, written = the_failure_file(tmp_path)
    extra = report["extra"]
    assert extra["postbox_not_open"] is True
    assert extra["tab_path_segments"] == segments and extra["tab_has_a_query"] is has_query
    assert extra["tab_ends_in_inbox"] is False
    assert extra["tab_postbox_route_counts"] == dict(zip(("path", "query", "fragment"), parts))
    assert extra["tab_postbox_headings"] == headings
    assert "made-up-" not in written and suffix not in written
    assert not page.asked and not page.context.request.gets


@pytest.mark.parametrize("value, explained", [
    ("10", True), ("2147483647", True), ("9223372036854775807", True),
    ("0", False), ("\u00b2", False), ("", False), ("9" * 5000, False),
    ("0" * 5000 + "10", True), ("0" * 5000, False)])
def test_a_page_size_may_be_the_largest_number_and_never_another_digit(value, explained):
    assert site._explained("size", value) is explained
