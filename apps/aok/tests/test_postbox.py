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


class Page:
    """A stand-in for the open Postfach tab. A reload brings `answers`
    through the listener the app put on it."""

    def __init__(self, url=PAGE_URL, answers=(), served=None, dialog=False, after=None,
                 password=0, idle=True):
        self.url, self.answers, self.dialog, self.after = url, list(answers), dialog, after
        self.password, self.idle = password, idle
        self.listeners, self.asked = [], []
        self.context = type("Context", (), {})()
        self.context.request = Request(served or {})

    def on(self, name, handler):
        self.listeners.append((name, handler))

    def reload(self, **kw):
        self.asked.append(("reload", kw.get("wait_until")))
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
    with pytest.raises(site.ListStopped) as stop:
        (call or site.list_documents)(page)
    assert stop.value.guard == guard, stop.value.guard


def served_list(*entries, **paging):
    return Resp(LIST_URL, listing(*entries, **paging))


# -- the list ---------------------------------------------------------------------

def test_a_read_entry_is_asked_for_its_attachments_and_each_pdf_is_a_document():
    page = Page(answers=[served_list(entry(1), entry(2, read=None), entry(3))], served={
        site.API_BASE + "/postbox-entries/" + E[1]: detail_of(
            1, attachment(1), attachment(2, kind="image/png"), attachment(3, day="2026-04-05T00:00:00Z")),
        site.API_BASE + "/postbox-entries/" + E[3]: detail_of(3),
    })
    got = site.list_documents(page)
    assert [(d["id"], d["date"], d["title"]) for d in got] == [
        (A[1], "2026-03-02", "1234_abc"), (A[3], "2026-04-05", "1234_abc")]
    # The unread entry was never asked for, and only entries shown as read.
    asked = [url for url, kw in page.context.request.gets]
    assert asked == [site.API_BASE + "/postbox-entries/" + E[1],
                     site.API_BASE + "/postbox-entries/" + E[3]]
    assert all(kw["max_redirects"] == 0 for url, kw in page.context.request.gets)
    assert site.left_aside() == {"unread": 1}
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
    {"totalElements": 1}, {"total": 1}, {"hasNext": False}, {"last": True},
    {"totalPages": 1}, {"page": {"totalElements": 1}}, {"meta": {"pagination": 1, "hasMore": False}},
])
def test_a_list_is_whole_only_when_it_says_so(paging):
    page = Page(answers=[Resp(LIST_URL, dict({"content": [entry(1, attachments=[attachment(1)])]}, **paging))])
    assert len(site.list_documents(page)) == 1


@pytest.mark.parametrize("body, guard", [
    ({"content": [entry(1, attachments=[])]}, "list_not_known_whole"),
    ([entry(1, attachments=[])], "list_not_known_whole"),
    ({"content": [entry(1, attachments=[])], "totalElements": 5}, "list_total_differs"),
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
    assert site.left_aside() == {"unread": 1}


def test_an_attachment_without_a_uuid_stops_the_list():
    bad = dict(attachment(1), id="../../x")
    stops(Page(answers=[served_list(entry(1, attachments=[bad]))]), "attachment_id_unrecognized")


def test_two_documents_with_one_id_stop_the_list():
    page = Page(answers=[served_list(entry(1, attachments=[attachment(1)]),
                                     entry(2, attachments=[attachment(1)]))])
    stops(page, "document_id_shared")


def test_a_list_nobody_heard_stops_and_so_do_two_different_ones():
    stops(Page(answers=[]), "list_not_heard")
    other = Resp("https://api.aok.de/in-and-outbox/postbox-entries?size=5", listing())
    stops(Page(answers=[served_list(), other]), "several_lists")


def test_calls_that_are_not_the_list_are_not_heard():
    page = Page(answers=[Resp("https://api.aok.de/in-and-outbox/config", {}),
                         Resp("https://evil.test/in-and-outbox/postbox-entries", {}),
                         Resp("https://api.aok.de/in-and-outbox/postbox-entries/" + E[1], {}),
                         Resp(LIST_URL, listing(), method="POST")])
    stops(page, "list_not_heard")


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


@pytest.mark.parametrize("answer, guard", [
    (Resp("x", {}, 401), "api_refused"),
    (Resp("x", {}, 429), "api_rate_limit"),
    (Resp("x", {}, 302), "api_redirected"),
    (Resp("x", {}, 500), "api_not_json"),
    (Resp("x", b"<html>", 200, "text/html"), "api_not_json"),
    (Resp("x", {"id": E[1], "attachments": "x"}), "attachments_unrecognized"),
    (Resp("x", {"id": E[2], "attachments": []}), "entry_id_unrecognized"),
    (RuntimeError("boom"), "api_unreadable"),
])
def test_an_entry_that_cannot_be_read_stops_the_list(answer, guard):
    page = Page(answers=[served_list(entry(1))],
                served={site.API_BASE + "/postbox-entries/" + E[1]: answer})
    stops(page, guard)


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
        with pytest.raises(site.ListStopped) as stop:
            site.document_address(bad)
        assert stop.value.guard == "document_id_refused"


# -- a document --------------------------------------------------------------------

def _download(page, tmp_path, document_id=A[1]):
    return site.download_document(page, "t", "2026-03-02", tmp_path / "x.pdf", document_id=document_id)


def _serve(tmp_path, answer):
    return Page(served={site.API_BASE + "/attachments/" + A[1]: answer})


def test_a_whole_pdf_is_asked_for_once_and_saved(tmp_path):
    reply = Resp("x", PDF, kind="application/pdf")
    page = _serve(tmp_path, reply)
    assert _download(page, tmp_path) is True
    assert (tmp_path / "x.pdf").read_bytes() == PDF
    assert [(u, kw["max_redirects"]) for u, kw in page.context.request.gets] == [
        (site.API_BASE + "/attachments/" + A[1], 0)]
    assert reply.disposed
    assert not [a for a in page.asked if a[0] in PRESSES]


@pytest.mark.parametrize("answer, guard", [
    (Resp("x", b"", 302), "download_redirected"),
    (Resp("x", b"", 401), "download_refused"),
    (Resp("x", b"", 403), "download_refused"),
    (Resp("x", b"", 429), "download_rate_limit"),
    (Resp("x", b"<html>", 200, "text/html"), "download_was_a_page"),
    (Resp("x", b"{}", 200, "application/json"), "download_not_a_pdf"),
    (Resp("x", b"not a pdf", 200, "application/pdf"), "download_not_a_pdf"),
])
def test_an_answer_that_is_not_the_document_stops_the_run(tmp_path, answer, guard):
    page = _serve(tmp_path, answer)
    stops(page, guard, lambda p: _download(p, tmp_path))
    assert not (tmp_path / "x.pdf").exists()


def test_an_answer_of_another_status_fails_this_document_alone(tmp_path):
    assert _download(_serve(tmp_path, Resp("x", b"", 404, "text/plain")), tmp_path) is False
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
