"""ING's own main against a made-up Postbox and archive.

Each run goes through the app's main as the panel starts it, with its real
stores, index and files and a made-up config and output folder. Only the tab
is stood in, by one that answers the two things this app asks of a page: its
rows, as _ROWS_JS hands them back, and the fetch of one link. So the app's
own session checks, listing, numbering, resolve_item and download_document
all run.

Its links work the way Apache Wicket's do, which ING's pages are probably
built with: each carries the version of the page it was read from, every
page opened is a new version, and only the page on screen answers a link.
Every PDF carries the name of the document it is, so a file is known by its
bytes and never by its name.

Whether ING's Postbox looks or answers like this is checked only on an
account (README). Every subject and date here is invented.
"""
from contextlib import contextmanager
import base64
import io
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import ing_docs as docs
import ing_site as site
sys.path.insert(0, str(Path(__file__).resolve().parent))
from supervised_page import SupervisedPage, Element, FORM, Request, Response
from paperpull_core import intake
from paperpull_core import storage as core_storage
from paperpull_core.models import State
from paperpull_core.run_reporting import ListNotRead

APP = Path(__file__).resolve().parents[1]
POSTBOX = site.URLS["documents"]
ARCHIVE = site.URLS["archive"]
LISTS = {"postbox": POSTBOX, "archive": ARCHIVE}
A_PAGE = {"state": "page", "password": False}


def pdf_of(document: str) -> bytes:
    """A PDF that opens, with a page, carrying which document it is."""
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.add_metadata({"/Subject": "document %s" % document})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue().ljust(4000, b" ")


def whose(body: bytes) -> str:
    return body.split(b"(document ", 1)[1].split(b")", 1)[0].decode()


def listed(document, kind, subject, date, unread=False, moves=False):
    """A Postbox row as it shows: its type, subject and date. `moves` gives
    it, in place of a download link, one that would archive it."""
    return {"doc": document, "kind": kind, "subject": subject, "date": date,
            "unread": unread, "moves": moves}


def statement(document, month=1, year=2026, **more):
    return listed(document, "Kontoauszug", "Kontoauszug %02d/%d" % (month, year),
                  "28.%02d.%d" % (month, year), **more)


def tax(document, year=2025):
    return listed(document, "Steuerbescheinigung", "Jahressteuerbescheinigung %d" % year,
                  "15.02.%d" % (year + 1))


# What the account tabs read answers on a Postbox of one account (#169).
NO_TABS = {"list": True, "loose": 0, "found": 0, "bars": []}


class _Locator:
    def __init__(self, bank, selector):
        self.bank, self.selector = bank, selector

    @property
    def first(self):
        return self

    def element_handle(self, timeout):
        assert timeout == 5000
        return Element(self.bank)

    def count(self):
        if self.selector == site._PARTS["wrapper"]:
            return 1
        return 1 if self.bank.password and "password" in self.selector else 0

    def inner_text(self, timeout=None):
        return self.bank.body


class Bank(SupervisedPage):
    """ING's banking site in the one tab a run works in.

    `lists` holds what the Postbox and its archive show. Each switch below
    names the lists that show what this app does not read whole, and
    `answer_with` what fetching a document answers in place of its PDF.
    What the app asked of the tab is kept, and anything it should never
    ask goes in `acted`."""

    def __init__(self):
        self.url = POSTBOX
        self.lists = {"postbox": [], "archive": []}
        self.version = 1
        self.pager, self.loading, self.cut, self.menus, self.blank = set(), set(), set(), set(), set()
        # A search or filter left set in the window, which finds nothing.
        # ING keeps it while the address carries its session id, and opening
        # the list by its own address clears it (MelleD, #203).
        self.filtered = set()
        self.password = False
        self.signs_out_at = None     # an address that opens ING's sign-in form
        self.body = ""
        self.answer_with = {}
        # What changes on the site as a document is fetched, by its name.
        self.at_fetch = {}
        self.gotos, self.looked, self.fetched, self.stale, self.acted = [], [], [], [], []
        self.routed = None           # the handler the app put on navigations
        self.main_frame = "main"     # the page's own frame, as a request names it
        self.init_supervised()

    def goto(self, url, **_):
        if self.list_session is not None:
            return self.list_session.navigate(url)
        self.gotos.append(url)
        self.version += 1
        self.url = url
        if url in LISTS.values():
            self.filtered.discard(site._list_area(url))
        if url == self.signs_out_at:
            self.password = True

    def wait_for_timeout(self, _ms):
        pass

    def route(self, _pattern, handler):
        self.routed = handler

    def unroute(self, _pattern, handler=None):
        self.routed = None

    def title(self):
        return "Internetbanking"

    def locator(self, selector):
        return _Locator(self, selector)

    def evaluate(self, js, arg=None):
        if js in ("() => performance.timeOrigin", site._FILTER_STATE_JS):
            return self.supervised_evaluate(js, arg)
        if isinstance(arg, dict) and "rowSelectors" in arg:
            return self._rows()
        if isinstance(arg, dict) and "mark" in arg and js == site._TABS_JS:
            return NO_TABS           # a Postbox of one account, no tab bar (#169)
        if isinstance(arg, dict) and "url" in arg and "const ppLimit" in js \
                and arg.get("host") == "banking.ing.de":
            return self._fetch(arg["url"])
        self.acted.append("an evaluate this app does not make")
        raise AssertionError(self.acted[-1])

    def _rows(self):
        area = site._list_area(self.url)
        self.looked.append(area)
        # A sign-in page shows no list.
        if area is None or area in self.blank or self.password:
            return {"table_present": False, "settled": True, "truncated": False,
                    "empty": False, "pagination": 0, "rows": []}
        rows = [] if area in self.filtered else [self._row(area, e) for e in self.lists[area]]
        return {"table_present": bool(rows), "settled": area not in self.loading,
                "truncated": area in self.cut, "empty": not rows,
                "pagination": int(area in self.pager), "rows": rows}

    def _row(self, area, e):
        action = "archivieren" if e["moves"] else "download"
        hrefs = [] if area in self.menus else [
            "%s?%d-1.-rows-%s-%s" % (LISTS[area], self.version, e["doc"], action)]
        return {"kind": e["kind"], "subject": e["subject"], "date": e["date"],
                "unread": e["unread"], "hrefs": hrefs}

    def _fetch(self, url):
        area = site._list_area(url)
        m = re.fullmatch(r"(\d+)-1\.-rows-(\w+)-(\w+)", urlsplit(url).query)
        if not area or not m:
            self.acted.append("fetched an address no row showed")
            raise AssertionError(self.acted[-1])
        version, name, action = int(m.group(1)), m.group(2), m.group(3)
        if action != "download":
            self.acted.append("fetched a link that would archive " + name)
        self.fetched.append(name)
        if name in self.at_fetch:
            self.at_fetch[name](self)
        # Only the page on screen answers a link, and a link read on an
        # earlier version of it answers with a page, as an expired one does.
        if version != self.version or site._list_area(self.url) != area:
            self.stale.append(name)
            return dict(A_PAGE)
        if not any(e["doc"] == name for e in self.lists[area]):
            return dict(A_PAGE)
        answer = self.answer_with.get(name)
        if answer == "expired":
            # ING let go of the page the link was read from, so its links
            # answer with a page until the list is opened afresh.
            self.answer_with[name] = ("expired", self.version)
            return dict(A_PAGE)
        if isinstance(answer, tuple):
            if answer[1] == self.version:
                return dict(A_PAGE)
            del self.answer_with[name]
            answer = None
        if answer == "page":
            return dict(A_PAGE)
        # The browser did not finish the fetch: the connection dropped, or
        # the link led on to another host, which a same-origin fetch refuses.
        if answer == "failed":
            return {"state": "failed"}
        if answer == "failed-once":
            del self.answer_with[name]
            return {"state": "failed"}
        if answer == "sign-in":
            return {"state": "page", "password": True}
        if answer == "large":
            raise RuntimeError(intake.READ_MARK + " of 10 bytes, 20")
        if isinstance(answer, int):
            return {"state": "status", "status": answer}
        body = answer if isinstance(answer, bytes) else pdf_of(name)
        return {"state": "file", "b64": base64.b64encode(body).decode()}


class Home:
    def __init__(self, tmp_path, monkeypatch, capsys):
        self.bank = Bank()
        self.capsys = capsys
        self.out = tmp_path / "out"
        self.config = json.loads((APP / "config.example.json").read_text(encoding="utf-8"))
        self.cfg = tmp_path / "config.json"
        self.configure(owner="Dana Example", output_dir=str(self.out),
                       profile_dir=str(tmp_path / "profile"), cdp_url="http://127.0.0.1:9",
                       delay_min_seconds=0, delay_max_seconds=0, default_start_date="")
        for name in ("_FILENAME_PATTERN", "_PATTERN_OWNER", "_FILENAME_OWNER"):
            monkeypatch.setattr(core_storage, name, getattr(core_storage, name))
        monkeypatch.setattr(docs.App, "page", lambda app: self.bank)
        monkeypatch.setattr(docs.App, "_on_its_site", lambda app: self.bank)
        monkeypatch.setattr(docs.App, "close", lambda app: None)
        # Nobody at a console, as under the panel, so a run that would wait
        # for the person stops instead.
        monkeypatch.setattr(docs.browser_launcher, "can_ask", lambda: False)
        monkeypatch.setattr(docs.browser_launcher, "_NOBODY_ANSWERED", False)
        monkeypatch.setattr("time.sleep", lambda *_a, **_kw: None)
        self.stopped = None

    def configure(self, **settings):
        self.config.update(settings)
        self.cfg.write_text(json.dumps(self.config), encoding="utf-8")

    def run(self, *flags):
        """The app's main and what it said, each run as a process of its own
        with no listing kept from the run before. A run that stops leaves on
        SystemExit, kept in `stopped`, and its code is answered."""
        self.capsys.readouterr()
        for kept in (self.bank.gotos, self.bank.looked, self.bank.fetched, self.bank.stale):
            kept.clear()
        site._listing.clear()
        self.stopped = None
        try:
            code = docs.main(["--config", str(self.cfg), *flags])
        except SystemExit as stop:
            self.stopped, code = stop, stop.code
        said = self.said = " ".join(self.capsys.readouterr().out.split())
        assert self.bank.acted == []
        # Only the two lists are ever opened, by their own addresses.
        assert set(self.bank.gotos) <= {POSTBOX, ARCHIVE}
        return code, said

    @property
    def why(self) -> str:
        """Why the list stopped the last run, read from the stop itself. The
        run names only the kind of the stop and never its reason."""
        at = self.stopped
        while at is not None and not isinstance(at, site.ListStopped):
            at = at.__context__
        assert at is not None, "no list stop ended the run"
        assert "(%s)" % type(at).__name__ in self.said
        assert " ".join(str(at).split()) not in self.said
        return str(at)

    def run_all(self, *flags):
        return self.run("--all", "--yes", *flags)

    def store(self, name: str) -> dict:
        path = self.out / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def on_disk(self) -> list:
        """Whose bytes each PDF under the output folder holds."""
        return sorted(whose(p.read_bytes()) for p in self.out.rglob("*.pdf"))

    def held(self) -> dict:
        """Whose bytes each saved record's file holds, by key."""
        return {key: whose(Path(rec["pdf_path"]).read_bytes())
                for key, rec in sorted(self.store("progress.json").items())
                if isinstance(rec, dict) and rec.get("downloaded_ok")}

    def failed(self) -> list:
        """The notes of each record that failed, by key."""
        return [rec.get("notes", "") for _key, rec in sorted(self.store("progress.json").items())
                if isinstance(rec, dict) and rec.get("state") == State.FAILED.value]

    def listed_whole(self) -> bool:
        return self.store("last-listing.json").get("complete") is True


@pytest.fixture
def home(tmp_path, monkeypatch, capsys):
    return Home(tmp_path, monkeypatch, capsys)


def discover_stops(home) -> str:
    """Discover stopped with its list not called whole, nothing recorded and
    nothing fetched, and what it said."""
    code, said = home.run("--discover")
    assert home.stopped is not None and code == 1
    assert not home.listed_whole()
    assert home.store("discovery.json") == {}
    assert home.bank.fetched == []
    return said


# -- a run that reads everything -------------------------------------------------

def test_a_run_saves_the_postbox_and_the_archive_each_with_its_own_bytes(home):
    home.bank.lists["postbox"] = [statement("P1", 1), tax("P2")]
    home.bank.lists["archive"] = [statement("A1", 1, 2019)]
    code, said = home.run_all()
    assert code == 0 and home.stopped is None
    assert home.on_disk() == ["A1", "P1", "P2"]
    assert sorted(home.held().values()) == ["A1", "P1", "P2"]
    assert home.listed_whole()
    assert home.bank.stale == []
    assert "Discovery complete. Documents known: 3" in said


def test_discover_lists_both_and_fetches_nothing(home):
    home.bank.lists["postbox"] = [statement("P1", 1)]
    home.bank.lists["archive"] = [tax("A1", 2019)]
    code, said = home.run("--discover")
    assert code == 0 and home.stopped is None
    assert home.bank.fetched == []
    assert len(home.store("discovery.json")) == 2
    assert home.listed_whole()
    assert "Discovery complete. Documents known: 2" in said


def test_discover_stops_when_a_statements_only_filter_replaces_the_rows(home, monkeypatch):
    bank = home.bank
    bank.lists["postbox"] = [statement("P1"), tax("P2")]
    bank.apply_filter = False
    observe = bank.expect_response

    @contextmanager
    def observe_filtered_rows(predicate, timeout):
        with observe(predicate, timeout) as pending:
            yield pending
            request = Request(bank.url, bank.main_frame)
            request.post_data = urlencode(dict(FORM, **{"erweiterterFilter:dokumentArten": "1"}))
            bank.listeners["request"](request)
            assert not predicate(Response(request))
            bank.listeners["requestfinished"](request)
            bank.table_epoch += 1
            bank.version += 1
            bank.lists["postbox"] = [statement("P1"), statement("P3", year=2020)]

    monkeypatch.setattr(bank, "expect_response", observe_filtered_rows)
    discover_stops(home)
    assert "the filter changed during the manual read" in home.why


@pytest.mark.parametrize("when", ["shorter-only", "overlap", "during-row-read"])
def test_discover_stops_when_a_shorter_filter_updates_the_rows_in_place(home, monkeypatch, when):
    bank = home.bank
    bank.lists["postbox"] = [statement("P1"), statement("P2", year=2020)]
    bank.apply_filter = when != "shorter-only"
    observe = bank.expect_response
    rows = bank._rows

    def submit_shorter():
        request = Request(bank.url, bank.main_frame)
        request.post_data = urlencode(dict(FORM, **{"erweiterterFilter:zeitraum:zeitraum": "MONATE3"}))
        bank.listeners["request"](request)
        return request

    def show_shorter(request):
        bank.lists["postbox"] = [statement("P1")]
        bank.listeners["requestfinished"](request)

    @contextmanager
    def observe_filtered_rows(predicate, timeout):
        with observe(predicate, timeout) as pending:
            yield pending
            if when != "during-row-read":
                request = submit_shorter()
                assert not predicate(Response(request))
                if when == "shorter-only":
                    show_shorter(request)
        if when == "overlap":
            # The maximum response has arrived and the form still shows
            # ten years when the shorter response overwrites its rows.
            show_shorter(request)

    def rows_after_shorter_response():
        if when == "during-row-read" and bank.maximum_address == bank.url and bank.listeners:
            show_shorter(submit_shorter())
        return rows()

    monkeypatch.setattr(bank, "expect_response", observe_filtered_rows)
    monkeypatch.setattr(bank, "_rows", rows_after_shorter_response)
    discover_stops(home)


def test_a_second_run_takes_nothing_again_though_its_list_comes_in_another_order(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2), tax("P3")]
    home.bank.lists["archive"] = [statement("A1", 1, 2019)]
    assert home.run_all()[0] == 0
    home.bank.lists["postbox"].reverse()
    code, said = home.run_all()
    assert code == 0
    assert home.bank.fetched == []
    assert home.on_disk() == ["A1", "P1", "P2", "P3"]
    assert said.count("Already downloaded and verified - skipping.") == 4


def test_a_document_moved_to_the_archive_is_not_taken_again(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2)]
    assert home.run_all()[0] == 0
    home.bank.lists["archive"] = [home.bank.lists["postbox"].pop()]
    code, _said = home.run_all()
    assert code == 0 and home.bank.fetched == []
    assert home.on_disk() == ["P1", "P2"]


def test_a_pilot_then_a_run_takes_each_document_once(home):
    home.configure(pilot_count=1)
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2)]
    assert home.run("--pilot")[0] == 0
    assert home.bank.fetched == ["P2"]
    assert home.run_all()[0] == 0
    assert home.bank.fetched == ["P1"]
    assert home.on_disk() == ["P1", "P2"]


def test_an_empty_postbox_and_archive_are_a_whole_list(home):
    code, said = home.run_all()
    assert code == 0 and home.stopped is None
    assert home.listed_whole()
    assert home.on_disk() == []
    assert "Discovery complete. Documents known: 0" in said


def test_a_filter_left_set_in_the_window_is_cleared_by_the_run_opening_each_list(home):
    """The tab shows the Postbox under a filter that finds nothing, only
    ING's notice, and the archive has one too. The run opens each list by
    its own address, even the one on screen, which clears the filter, and
    takes what both hold."""
    home.configure(read_archive=True)
    home.bank.lists["postbox"] = [statement("P1", 1)]
    home.bank.lists["archive"] = [statement("A1", 1, 2019)]
    home.bank.url = POSTBOX + ";jsessionid=0?7"
    home.bank.filtered = {"postbox", "archive"}
    code, _said = home.run_all()
    assert code == 0 and home.stopped is None
    assert home.on_disk() == ["A1", "P1"] and home.listed_whole()


def test_read_archive_false_never_opens_the_archive(home):
    home.configure(read_archive=False)
    home.bank.lists["postbox"] = [statement("P1", 1)]
    home.bank.lists["archive"] = [statement("A1", 1, 2019)]
    code, _said = home.run_all()
    assert code == 0
    assert ARCHIVE not in home.bank.gotos and "archive" not in home.bank.looked
    assert home.on_disk() == ["P1"]


def test_no_document_link_is_kept_on_disk(home):
    """A link carries the page it was read from, and may carry the session,
    so only the list's own address is written anywhere."""
    home.bank.lists["postbox"] = [statement("P1", 1)]
    home.bank.lists["archive"] = [statement("A1", 1, 2019)]
    assert home.run_all()[0] == 0
    written = [p for p in home.out.rglob("*") if p.is_file() and p.suffix != ".pdf"]
    assert written
    for path in written:
        assert "-rows-" not in path.read_text(encoding="utf-8", errors="replace"), path.name


class BankOfPlaces(Bank):
    """A Postbox whose links name a row by its place in the list, followed
    against the list as the server holds it when the link is fetched, the
    way a page framework's list may. The page on screen shows the rows as
    they were when it was last opened, and only an opening shows newer."""

    def __init__(self):
        super().__init__()
        self.shown = {"postbox": [], "archive": []}
        self.after_first_fetch = None

    def goto(self, url, **kw):
        response = super().goto(url, **kw)
        area = site._list_area(url)
        if area:
            self.shown[area] = list(self.lists[area])
        return response

    @contextmanager
    def expect_response(self, predicate, timeout):
        with super().expect_response(predicate, timeout) as pending:
            yield pending
        area = site._list_area(self.url)
        self.shown[area] = list(self.lists[area])

    def _rows(self):
        area = site._list_area(self.url)
        self.looked.append(area)
        rows = [] if area is None else [
            {"kind": e["kind"], "subject": e["subject"], "date": e["date"],
             "unread": e["unread"],
             "hrefs": ["%s?%d-1.-rows-%d-download" % (LISTS[area], self.version, place)]}
            for place, e in enumerate(self.shown[area])]
        return {"table_present": bool(rows), "settled": True, "truncated": False,
                "empty": area is not None and not rows, "pagination": 0, "rows": rows}

    def _fetch(self, url):
        area = site._list_area(url)
        m = re.fullmatch(r"(\d+)-1\.-rows-(\d+)-download", urlsplit(url).query)
        version, place = int(m.group(1)), int(m.group(2))
        if version != self.version or site._list_area(self.url) != area \
                or place >= len(self.lists[area]):
            return dict(A_PAGE)
        name = self.lists[area][place]["doc"]
        self.fetched.append(name)
        if self.after_first_fetch:
            arrives, self.after_first_fetch = self.after_first_fetch, None
            arrives()
        return {"state": "file", "b64": base64.b64encode(pdf_of(name)).decode()}


def test_a_document_arriving_mid_run_moves_no_link_onto_its_neighbor(home):
    """Each document's link is read from its list opened afresh, never from
    the page an earlier document left on screen. Read from that page, every
    link after a new arrival would name its neighbor, and February's record
    would hold March's PDF."""
    bank = home.bank = BankOfPlaces()
    bank.lists["postbox"] = [statement("P3", 3), statement("P2", 2), statement("P1", 1)]
    bank.after_first_fetch = lambda: bank.lists["postbox"].insert(0, tax("NEW", 2026))
    code, said = home.run_all()
    assert code == 0 and home.stopped is not None
    assert not home.listed_whole() and "filtered list changed" in home.why
    assert bank.fetched == ["P3"] and home.on_disk() == ["P3"]
    # A new discovery may safely continue. No completed document is fetched twice.
    code, said = home.run_all()
    assert code == 0 and home.stopped is None, said
    assert sorted(bank.fetched) == ["NEW", "P1", "P2"]
    assert home.on_disk() == ["NEW", "P1", "P2", "P3"]
    held = home.held()
    assert len(held) == 4
    for key, whose_bytes in held.items():
        if whose_bytes == "NEW":
            continue
        month = re.search(r"2026-(\d\d)-28", key).group(1)
        assert whose_bytes == "P%d" % int(month), key


# -- rows passed over are said, and left alone ---------------------------------

def test_a_document_marked_unread_is_said_and_left_as_it_is_when_include_unread_is_off(home):
    home.configure(include_unread=False)
    home.bank.lists["postbox"] = [statement("P1", 1), statement("U1", 2, unread=True)]
    code, said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["P1"]
    assert "U1" not in home.bank.fetched
    assert ("!! 1 document(s) in the ING list are marked unread in the Postbox and "
            "include_unread is false") in said
    assert home.listed_whole()


def test_a_document_marked_unread_is_taken_too_by_default(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("U1", 2, unread=True)]
    code, said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["P1", "U1"]
    assert "are marked unread" not in said


def test_a_link_that_would_change_something_is_never_fetched(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("M1", 2, moves=True)]
    code, said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["P1"]
    assert "M1" not in home.bank.fetched
    assert "!! 1 document(s) in the ING list link to an address this app does not follow" in said


def test_a_document_with_no_date_this_app_reads_is_said_and_the_rest_saved(home):
    home.bank.lists["postbox"] = [statement("P1", 1), dict(statement("H1", 2), date="Heute")]
    code, said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["P1"]
    assert "!! 1 document(s) in the ING list carry no date this app can read," in said
    assert home.listed_whole()


def test_a_list_where_no_document_has_a_date_this_app_reads_is_not_read(home):
    home.bank.lists["postbox"] = [dict(statement("H1", 2), date="Heute")]
    said = discover_stops(home)
    assert "no document in the list carries a date this app can read" in home.why


# -- the list is whole or it is not called whole --------------------------------

@pytest.mark.parametrize("area", ["postbox", "archive"])
@pytest.mark.parametrize("switch,words", [
    ("pager", "has a further page or a show-more button, which this app does not press"),
    ("loading", "was still loading its rows"),
    ("cut", "shows more rows than this app reads at once"),
    ("menus", "shows no download link in its rows, and the link may sit in a menu"),
    ("blank", "showed no rows this app reads"),
])
def test_a_list_not_read_whole_records_nothing_of_either_list(home, switch, words, area):
    home.bank.lists["postbox"] = [statement("P1", 1)]
    home.bank.lists["archive"] = [statement("A1", 1, 2019)]
    getattr(home.bank, switch).add(area)
    discover_stops(home)
    where = "the Postbox archive" if area == "archive" else "the Postbox"
    assert "%s %s" % (where, words) in home.why


def test_a_run_whose_list_is_not_read_whole_fetches_nothing(home):
    home.bank.lists["postbox"] = [statement("P1", 1)]
    home.bank.pager.add("archive")
    code, _said = home.run_all()
    assert home.stopped is not None and code == 1
    assert home.bank.fetched == [] and home.on_disk() == []


def test_a_list_that_signs_out_partway_records_nothing(home):
    home.bank.lists["postbox"] = [statement("P1", 1)]
    home.bank.lists["archive"] = [statement("A1", 1, 2019)]
    home.bank.signs_out_at = ARCHIVE
    code, said = home.run("--discover")
    assert isinstance(home.stopped, SystemExit) and code == 0
    assert "!! ING answered the list as signed out, so this run stops here." in said
    assert home.store("discovery.json") == {}
    assert not home.listed_whole()


@pytest.mark.parametrize("how,words", [
    ("password", "!! ING appears to have signed you out."),
    ("challenge", "Stopped. Please resolve it yourself in the browser window."),
])
def test_a_run_signed_out_or_asked_to_confirm_stops_before_reading_the_list(home, how, words):
    home.bank.lists["postbox"] = [statement("P1", 1)]
    if how == "password":
        home.bank.password = True
    else:
        home.bank.body = "Bitte bestätige deine Anmeldung in der ING-App."
    code, said = home.run_all()
    assert isinstance(home.stopped, SystemExit) and code == 0
    assert words in said
    assert home.bank.looked == [] and home.bank.fetched == []
    assert not home.listed_whole()


def test_resume_whose_list_stops_takes_nothing_and_says_to_list_again(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2)]
    assert home.run("--discover")[0] == 0
    home.bank.pager.add("postbox")
    _code, said = home.run("--resume")
    assert isinstance(home.stopped, ListNotRead)
    assert home.bank.fetched == []
    assert home.store("progress.json") == {}
    assert not home.listed_whole()
    assert "The ING list could not be read again whole" in said


# -- one document --------------------------------------------------------------

def test_a_link_answered_with_a_page_is_read_again_from_the_list_opened_afresh(home):
    home.bank.lists["postbox"] = [statement("P1", 1)]
    home.bank.answer_with["P1"] = "expired"
    code, _said = home.run_all()
    assert code == 0
    assert home.bank.fetched == ["P1", "P1"]
    assert home.bank.stale == []
    assert home.on_disk() == ["P1"]


def test_a_document_answered_with_a_page_twice_fails_and_the_next_run_takes_it(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2)]
    home.bank.answer_with["P2"] = "page"
    code, _said = home.run_all()
    assert code == 1 and home.stopped is None
    assert home.bank.fetched.count("P2") == 2
    assert home.on_disk() == ["P1"]
    assert any("its link may have expired" in notes for notes in home.failed())
    del home.bank.answer_with["P2"]
    code, _said = home.run_all()
    assert code == 0
    assert home.bank.fetched == ["P2"]
    assert home.on_disk() == ["P1", "P2"]


def test_a_fetch_the_browser_did_not_finish_twice_fails_and_says_so(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2)]
    home.bank.answer_with["P2"] = "failed"
    code, _said = home.run_all()
    assert code == 1 and home.stopped is None
    assert home.bank.fetched.count("P2") == 2
    assert home.on_disk() == ["P1"]
    notes = home.failed()
    assert any("could not be fetched" in n for n in notes)
    assert not any("its link may have expired" in n for n in notes)


def test_a_fetch_the_browser_did_not_finish_once_is_tried_again_after_a_reload(home):
    home.bank.lists["postbox"] = [statement("P1", 1)]
    home.bank.answer_with["P1"] = "failed-once"
    code, _said = home.run_all()
    assert code == 0
    assert home.bank.fetched == ["P1", "P1"]
    assert home.on_disk() == ["P1"]


def test_a_document_over_the_size_limit_saves_nothing(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2)]
    home.bank.answer_with["P2"] = "large"
    code, said = home.run_all()
    assert code == 1 and home.stopped is None
    assert home.on_disk() == ["P1"]
    assert ("Could not capture this document. Nothing was saved, and the next run "
            "tries it again.") in said


def test_opening_a_single_pdf_zip_keeps_its_title_out_of_the_log(home, caplog):
    subject = "Kontoauszug synthetic private subject"
    home.bank.lists["postbox"] = [listed("Z1", "Kontoauszug", subject, "28.01.2026")]
    archive = io.BytesIO()
    with ZipFile(archive, "w") as zipped:
        zipped.writestr("synthetic-member.pdf", pdf_of("Z1"))
    home.bank.answer_with["Z1"] = archive.getvalue()

    with caplog.at_level("INFO", logger=docs.log.name):
        assert home.run_all()[0] == 0

    assert home.on_disk() == ["Z1"]
    assert subject not in caplog.text


def test_a_document_answered_with_an_error_fails_and_the_run_carries_on(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2)]
    home.bank.answer_with["P2"] = 500
    code, _said = home.run_all()
    assert code == 1 and home.stopped is None
    assert home.bank.fetched == ["P2", "P1"]
    assert home.on_disk() == ["P1"]
    assert any("ING answered with status 500" in notes for notes in home.failed())


@pytest.mark.parametrize("answer", ["sign-in", 401, 403])
def test_a_document_answered_as_signed_out_while_the_list_still_reads_fails_alone(home, answer):
    """A document refused with a 401, a 403 or a sign-in page stopped the
    run as signed out, so every run stopped at that document and Continue
    stopped there again (#124). The list is opened and read again, and a
    list that still reads leaves the refusal that document's own."""
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2), statement("P3", 3)]
    home.bank.answer_with["P2"] = answer
    code, said = home.run_all()
    assert code == 1 and home.stopped is None
    assert home.bank.fetched == ["P3", "P2", "P1"]
    assert home.on_disk() == ["P1", "P3"]
    assert ("Could not capture this document. Nothing was saved, and the next run "
            "tries it again.") in said
    assert "signed out" not in said
    assert home.bank.gotos == [POSTBOX, ARCHIVE, POSTBOX]
    assert [area for area, _ in home.bank.manual_filters] == [
        "postbox", "archive", "postbox"]
    assert home.bank.list_requests == [{"method": "GET", "url": POSTBOX}] * 3
    assert home.bank.stale == []
    del home.bank.answer_with["P2"]
    code, _said = home.run_all()
    assert code == 0
    assert home.bank.fetched == ["P2"]
    assert home.on_disk() == ["P1", "P2", "P3"]


@pytest.mark.parametrize("answer", ["sign-in", 401, 403])
def test_a_document_answered_as_signed_out_and_a_list_signed_out_after_it_stops_the_run(home, answer):
    home.bank.apply_filter = False
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2), statement("P3", 3)]
    home.bank.answer_with["P2"] = answer
    home.bank.at_fetch["P2"] = lambda bank: setattr(bank, "signs_out_at", POSTBOX)
    code, said = home.run_all()
    assert isinstance(home.stopped, SystemExit) and code == 0
    assert not isinstance(home.stopped, ListNotRead)
    assert home.bank.fetched == ["P3", "P2"]
    assert home.on_disk() == ["P3"]
    assert home.failed() == []
    assert "!! ING answered as signed out instead of with the document." in said
    assert "Stopped. Everything downloaded so far is saved." in said


def test_a_document_answered_as_signed_out_and_a_list_that_stops_after_it_leaves_the_list_unread(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2), statement("P3", 3)]
    home.bank.answer_with["P2"] = 403
    home.bank.at_fetch["P2"] = lambda bank: bank.pager.add("postbox")
    _code, said = home.run_all()
    assert isinstance(home.stopped, ListNotRead)
    assert home.bank.fetched == ["P3", "P2"]
    assert home.on_disk() == ["P3"]
    assert home.failed() == []
    assert "The ING list could not be read again whole" in said


def empties_on_the_next_open(bank):
    """The Postbox shows ING's notice that nothing matches once it is next
    opened by its own address."""
    real = bank.goto

    def goto(url, **kw):
        bank.lists["postbox"] = []
        return real(url, **kw)
    bank.goto = goto


def rows_time_out(bank):
    real = bank.evaluate

    def evaluate(js, arg=None):
        if isinstance(arg, dict) and "rowSelectors" in arg:
            raise TimeoutError("Timeout 30000ms exceeded")
        return real(js, arg)
    bank.evaluate = evaluate


def does_not_open(bank):
    def goto(url, **kw):
        bank.gotos.append(url)
        raise TimeoutError("Timeout 30000ms exceeded")
    bank.goto = goto


# What the list read again after a refusal can show that says neither that
# the session ended nor that it still holds.
NOT_ANSWERED = {"empty": empties_on_the_next_open, "rows time out": rows_time_out,
                "does not open": does_not_open}


@pytest.mark.parametrize("after", sorted(NOT_ANSWERED))
def test_a_document_refused_and_a_list_that_does_not_answer_after_it_leaves_the_list_unread(home, after):
    """A Postbox that comes back empty was taken as a list that still reads,
    so the document failed alone and every document after it went on to an
    empty list. Neither an empty list nor one that does not come says the
    session ended, so the run stops with the list unread and the refused
    document left as it was for the next run that lists."""
    home.bank.apply_filter = False
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2), statement("P3", 3)]
    home.bank.answer_with["P2"] = 403
    home.bank.at_fetch["P2"] = NOT_ANSWERED[after]
    _code, said = home.run_all()
    assert isinstance(home.stopped, ListNotRead), said
    assert home.bank.fetched == ["P3", "P2"]
    assert home.on_disk() == ["P3"]
    assert home.failed() == []
    assert "signed out" not in said
    assert "The ING list could not be read again whole" in said


def test_a_document_gone_from_the_list_fails_and_nothing_is_fetched_for_it(home):
    home.bank.lists["postbox"] = [statement("P1", 1), statement("P2", 2)]
    assert home.run("--discover")[0] == 0
    home.bank.lists["postbox"].pop()
    code, _said = home.run("--resume")
    assert code == 1 and home.stopped is None
    assert home.bank.fetched == ["P1"]
    assert home.on_disk() == ["P1"]
    assert any("the Postbox no longer lists this document" in notes for notes in home.failed())


# -- documents alike -------------------------------------------------------------

@pytest.mark.parametrize("unread", [False, True], ids=["already-read", "stays-unread"])
def test_a_filtered_refresh_cannot_save_a_document_again_under_its_twin(home, monkeypatch, unread):
    bank = home.bank
    bank.lists["postbox"] = [statement("T1", unread=unread), statement("T2", unread=unread)]
    observe = bank.expect_response

    @contextmanager
    def reverse_after_first_fetch(predicate, timeout):
        with observe(predicate, timeout) as pending:
            yield pending
        if bank.fetched == ["T1"]:
            bank.lists["postbox"].reverse()

    monkeypatch.setattr(bank, "expect_response", reverse_after_first_fetch)
    home.run_all()

    assert isinstance(home.stopped, ListNotRead)
    assert bank.fetched == ["T1"]
    assert home.on_disk() == ["T1"]
    assert list(home.held().values()) == ["T1"]
    assert not home.listed_whole()


def test_two_documents_alike_are_each_saved_with_their_own_bytes_once(home):
    home.bank.apply_filter = False
    home.bank.lists["postbox"] = [statement("T1", 1), statement("T2", 1)]
    assert home.run_all()[0] == 0
    assert home.on_disk() == ["T1", "T2"]
    assert sorted(home.held().values()) == ["T1", "T2"]
    home.bank.lists["postbox"].reverse()
    assert home.run_all()[0] == 0
    assert home.bank.fetched == []
    assert home.on_disk() == ["T1", "T2"]


def test_a_document_alike_to_one_saved_is_left_rather_than_guessed_at(home):
    """ING's links last one listing, so a later run cannot tell which of two
    documents alike was saved. It saves neither again rather than guess."""
    home.bank.apply_filter = False
    home.bank.lists["postbox"] = [statement("T1", 1), statement("T2", 1)]
    home.bank.answer_with["T2"] = 500
    assert home.run_all()[0] == 1
    assert home.on_disk() == ["T1"]
    del home.bank.answer_with["T2"]
    code, _said = home.run_all()
    assert code == 1 and home.stopped is None
    assert home.bank.fetched == []
    assert home.on_disk() == ["T1"]


def test_two_documents_alike_but_for_their_kind_are_each_saved(home):
    subject = "Kontoauszug und Steuerbescheinigung 2025"
    home.bank.lists["postbox"] = [listed("K1", "Kontoauszug", subject, "02.01.2026"),
                                  listed("K2", "Steuerbescheinigung", subject, "02.01.2026")]
    code, _said = home.run_all()
    assert code == 0
    assert home.on_disk() == ["K1", "K2"]
    assert sorted(home.held().values()) == ["K1", "K2"]


# -- login -----------------------------------------------------------------------

@pytest.mark.parametrize("rows", [[statement("P1", 1)], []], ids=["rows", "empty"])
def test_login_says_success_when_the_postbox_answers_with_its_list(home, rows):
    home.bank.lists["postbox"] = rows
    code, said = home.run("--login")
    assert code == 0
    assert "Success: connected, and ING shows your Postbox list." in said
    assert home.bank.fetched == []


@pytest.mark.parametrize("how,words", [
    ("password", "Connected, but ING shows a signed-out page."),
    ("blank", "Connected, but the Postbox list did not load"),
    ("challenge", "!! Security challenge detected"),
])
def test_login_never_says_success_when_the_list_does_not_answer(home, how, words):
    home.bank.lists["postbox"] = [statement("P1", 1)]
    if how == "password":
        home.bank.password = True
    elif how == "blank":
        home.bank.blank.add("postbox")
    else:
        home.bank.body = "Bitte bestätige deine Anmeldung in der ING-App."
    code, said = home.run("--login")
    assert code == 0
    assert words in said
    assert "Success" not in said
    assert home.bank.fetched == []
