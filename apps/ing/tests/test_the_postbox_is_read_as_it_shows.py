"""How the Postbox is read: as its page shows it, row by row, pressing
nothing, and stopping rather than guessing when a list is not read whole.

The rows here are invented, in the shape _ROWS_JS hands back. Whether ING's
page shows its rows that way is checked only on an account (README)."""
import base64
import copy
import inspect
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ing_site as site
from paperpull_core import intake
from supervised_page import SupervisedPage, Element, Request

POSTBOX = "https://banking.ing.de/app/postbox/postbox"
ARCHIVE = "https://banking.ing.de/app/postbox/postbox_archiv"
OBLIGO = "https://banking.ing.de/app/obligo"


def link(name, base=POSTBOX):
    return f"{base}?1-1.-rows-{name}-download"


def row(name="d1", kind="Kontoauszug", subject="Kontoauszug 1/2026", date="31.01.2026",
        unread=False, hrefs=None, base=POSTBOX):
    return {"kind": kind, "subject": subject, "date": date, "unread": unread,
            "hrefs": [link(name, base)] if hrefs is None else list(hrefs)}


def look(*rows, table=True, settled=True, truncated=False, empty=False, pagination=0):
    return {"table_present": table, "settled": settled, "truncated": truncated,
            "empty": empty, "pagination": pagination, "rows": list(rows)}


EMPTY = look(table=False, empty=True)


def pdf(name):
    return b"%PDF-1.4\n% " + name.encode() + b"\n%%EOF\n"


def file_answer(data):
    return {"state": "file", "b64": base64.b64encode(data).decode()}


class _Count:
    def __init__(self, n, page):
        self.n, self.page = n, page

    @property
    def first(self):
        return self

    def element_handle(self, timeout):
        return Element(self.page)

    def count(self):
        return self.n


class Page(SupervisedPage):
    """A tab on ING's banking host. `areas` holds what each list shows, as
    _ROWS_JS would hand it back (or a function of the page), and `files`
    what fetching each link answers. A link not in `files` answers as an
    expired one may: with a page."""

    def __init__(self, url=POSTBOX, areas=None, files=None):
        self.url = url
        self.areas = dict(areas or {})
        self.files = dict(files or {})
        self.lands = {}          # an address that opens another page
        self.password = False    # ING's sign-in form on screen
        self.version = 0         # goes up with each page opened
        self.gotos, self.looks, self.fetched = [], [], []
        self.init_supervised()

    def goto(self, url, **_):
        if self.list_session is not None:
            return self.list_session.navigate(url)
        self.gotos.append(url)
        self.version += 1
        self.reset_period()
        self.url = self.lands.get(url, url)

    def wait_for_timeout(self, _ms):
        pass

    def title(self):
        return "ING Banking"

    def locator(self, selector):
        return _Count(1 if (self.password and "password" in selector) or
                      selector == site._PARTS["wrapper"] else 0, self)

    def evaluate(self, js, arg=None):
        if js in ("() => performance.timeOrigin", site._FILTER_STATE_JS, site._PERIOD_JS):
            return self.supervised_evaluate(js, arg)
        if isinstance(arg, dict) and "rowSelectors" in arg:
            area = site._list_area(self.url)
            self.looks.append((area, arg["scroll"]))
            seen = self.areas.get(area, look(table=False))
            seen = seen(self) if callable(seen) else seen
            if isinstance(seen, Exception):
                raise seen
            result = copy.deepcopy(seen)
            if (self.maximum_address == self.url and not callable(self.areas.get(area))
                    and isinstance(result, dict) and isinstance(result.get("rows"), list)):
                for r in result["rows"]:
                    if isinstance(r, dict) and isinstance(r.get("hrefs"), list):
                        r["hrefs"] = [re.sub(r"\?1-1\.-rows-", f"?{self.version}-1.-rows-", h)
                                      if isinstance(h, str) and site._safe_download(h) else h
                                      for h in r["hrefs"]]
            return result
        if isinstance(arg, dict) and "mark" in arg and js == site._TABS_JS:
            # A Postbox of one account shows no tab bar (#169).
            return {"list": True, "loose": 0, "found": 0, "bars": []}
        if isinstance(arg, dict) and "url" in arg:
            assert "const ppLimit" in js          # read through intake, to its limit
            assert arg["host"] == "banking.ing.de"
            self.fetched.append(arg["url"])
            address = arg["url"]
            if (self.maximum_address == self.url and
                    not callable(self.areas.get(site._list_area(self.url)))):
                address = re.sub(r"\?\d+-1\.-rows-", "?1-1.-rows-", address)
            answer = self.files.get(address, {"state": "page", "password": False})
            answer = answer(self) if callable(answer) else answer
            if isinstance(answer, Exception):
                raise answer
            return answer
        raise AssertionError("an evaluate this app does not make")


def numbered(rows):
    """Rows numbered among those alike, as a first Discover numbers them."""
    seen, out = {}, []
    for r in rows:
        k = (r["title"], r["date"], r["account"], site.filed_category(r))
        out.append((seen.get(k, 0), True))
        seen[k] = seen.get(k, 0) + 1
    return out


def fetch_one(page, out, title="Kontoauszug 1/2026", date="2026-01-31", occurrence=0,
              twins=1, config=None):
    config = {"read_archive": False} if config is None else config
    site._all_rows(page, config, fresh="rows" not in site._listing)
    with site.guarded_download_batch(page, config):
        row = site.resolve_item(page, title, date, "", occurrence, category=site.ACCOUNT,
                                number_rows=numbered, twins=twins, config=config)
        if row is None:
            raise RuntimeError("the Postbox no longer lists this document")
        site.activate_guarded_download_area(page, row["source"], row.get("tab") or "", config)
        return site.download_document(page, title, date, out, occurrence, category=site.ACCOUNT,
                                      number_rows=numbered, twins=twins, config=config)


# -- addresses ----------------------------------------------------------------

@pytest.mark.parametrize("address,area", [
    (POSTBOX, "postbox"),
    (POSTBOX + "?3", "postbox"),
    (POSTBOX + ";jsessionid=0A1B2C", "postbox"),
    ("https://banking.ing.de/app/postbox", "postbox"),
    ("https://banking.ing.de/app/postbox/", "postbox"),
    (ARCHIVE, "archive"),
    (ARCHIVE + "?7", "archive"),
    (OBLIGO, None),
    (POSTBOX + "/extra", None),
    ("http://banking.ing.de/app/postbox/postbox", None),
    ("https://www.ing.de/app/postbox/postbox", None),
    ("https://banking.ing.de.example/app/postbox/postbox", None),
    ("about:blank", None),
    ("", None),
])
def test_which_list_an_address_shows(address, area):
    assert site._list_area(address) == area


@pytest.mark.parametrize("href", [
    link("3"),
    link("0", ARCHIVE),
    "https://banking.ing.de/app/postbox/postbox?6-1.ILinkListener-rows-2-download",
    "https://banking.ing.de/app/postbox/dokument.pdf?id=0a1b2c",
])
def test_a_download_link_on_the_banking_host_is_followed(href):
    assert site._safe_download(href)


@pytest.mark.parametrize("href", [
    "http://banking.ing.de/app/postbox/postbox?1-1.-rows-3-download",
    "https://www.ing.de/app/postbox/postbox?1-1.-rows-3-download",
    "https://banking.ing.de.example/app/postbox?download",
    "https://user:secret@banking.ing.de/app/postbox/postbox?download",
    "https://banking.ing.de/postbox/download",
    "https://banking.ing.de/app/logout",
    "https://banking.ing.de/app/postbox/postbox?1-1.-rows-3-archivieren",
    "https://banking.ing.de/app/postbox/postbox?1-1.-rows-3-%61rchivieren",
    "https://banking.ing.de/app/postbox/postbox?1-1.-rows-3-l%C3%B6schen",
    "https://banking.ing.de/app/postbox/postbox?1-1.-rows-3-markAsRead",
    "https://banking.ing.de/app/postbox/postbox?1-1.-rows-3-unread",
    "https://banking.ing.de/app/postbox/postbox?1-1.-rows-3-archive",
    "https://banking.ing.de/app/postbox/postbox?action=%61rchive",
    "https://banking.ing.de/app/postbox/postbox?1-1.-rows-3-move",
    "https://banking.ing.de/app/postbox/postbox?do=read",
    "https://banking.ing.de/app/postbox/postbox?1-1.-rows-3-delete",
    "https://banking.ing.de/app/ueberweisung/neu?download",
    "javascript:alert(1)",
    "",
])
def test_a_link_that_could_change_something_is_never_followed(href):
    assert not site._safe_download(href)


@pytest.mark.parametrize("text,last4", [
    ("Kontoauszug zu DE12 5001 0517 0123 4567 89", "6789"),
    ("Kontoauszug zu DE12500105170123456789", "6789"),
    ("Kreditkartenabrechnung 1234********5678 per 30.04.2026", "5678"),
    ("Kreditkarte ****4321", "4321"),
    ("Depotauszug zu Depot 509999999", "9999"),
    ("Kontoauszug Konto-Nr. 1234567890", "7890"),
    ("Kontoauszug 1/2026", ""),
    ("Mitteilung zu deinem Konto", ""),
    ("", ""),
])
def test_a_row_names_its_account_by_its_last_four_digits_only(text, last4):
    assert site._account(text) == last4


# -- one look at a list -------------------------------------------------------

@pytest.mark.parametrize("answer", [
    None,
    [],
    "rows",
    dict(look(), pagination=-1),
    dict(look(), pagination=True),
    dict(look(), pagination="1"),
    {k: v for k, v in look().items() if k != "settled"},
    dict(look(), settled="yes"),
    dict(look(), rows={"0": row()}),
    look("not a row"),
    look(dict(row(), kind=None)),
    look(dict(row(), unread="no")),
    look(dict(row(), hrefs="https://banking.ing.de/app/x")),
    look(row(hrefs=[link(str(i)) for i in range(site._MAX_LINKS + 2)])),
    look(row(hrefs=[""])),
    look(row(hrefs=[7])),
    look(row(hrefs=["https://banking.ing.de/app/" + "x" * 9000])),
])
def test_an_answer_in_a_shape_this_app_does_not_read_stops_the_list(answer):
    page = Page(areas={"postbox": answer})
    with pytest.raises(site.ListStopped, match="shape"):
        site._look(page, scroll=False)


def test_a_rows_words_are_read_with_their_spaces_tidied():
    page = Page(areas={"postbox": look(row(kind=" Konto\nauszug ", subject="Auszug \t 1/2026"))})
    seen = site._look(page, scroll=True)
    assert (seen["rows"][0]["kind"], seen["rows"][0]["subject"]) == ("Konto auszug", "Auszug 1/2026")
    assert page.looks == [("postbox", True)]


def test_a_look_the_page_could_not_answer_stops_or_finds_the_session_ended():
    page = Page(areas={"postbox": RuntimeError("Execution context was destroyed")})
    with pytest.raises(site.ListStopped):
        site._look(page, scroll=False)
    page.password = True
    with pytest.raises(site.SessionExpired):
        site._look(page, scroll=False)


# -- one list -----------------------------------------------------------------

def test_rows_passed_over_are_counted_by_why_and_only_rows_with_a_date_are_documents():
    page = Page(areas={"postbox": look(
        row("d1"),
        row("d2", subject="Kontoauszug 2/2026", date="28.02.2026", unread=True),
        row(subject="Kontoauszug 3/2026", date="31.03.2026", hrefs=[]),
        row(subject="Kontoauszug 4/2026", date="30.04.2026", hrefs=[link("a"), link("b")]),
        row(subject="Kontoauszug 5/2026", date="31.05.2026",
            hrefs=["https://banking.ing.de/app/logout"]),
        row(kind="", subject="Januar 2026", date="", hrefs=[]),       # a heading
        row("d7", subject="Kontoauszug 7/2026", date=""),
    )})
    area = site._read_area(page, "postbox", {"include_unread": False})
    assert [r["subject"] for r in area["rows"]] == ["Kontoauszug 1/2026"]
    assert (area["rows"][0]["date"], area["rows"][0]["date_text"]) == ("2026-01-31", "31.01.2026")
    assert area["skipped"] == {"unread": 1, "no_link": 1, "unclear": 1, "refused": 1}
    assert area["undated"] == 1
    assert len(area["candidates"]) == 6


def test_unread_rows_are_read_unless_include_unread_is_off():
    page = Page(areas={"postbox": look(row("d1", unread=True))})
    area = site._read_area(page, "postbox", {})
    assert len(area["rows"]) == 1 and area["skipped"]["unread"] == 0
    area = site._read_area(page, "postbox", {"include_unread": False})
    assert area["rows"] == [] and area["skipped"]["unread"] == 1


@pytest.mark.parametrize("seen,said", [
    (look(row(), truncated=True), "more rows than"),
    (look(row(), settled=False), "still loading"),
    (look(row(), pagination=1), "further page"),
    (look(row(kind="", subject="Januar 2026", date="", hrefs=[])), "no rows this app reads"),
    (look(table=False), "no rows this app reads"),
    (look(row(hrefs=[]), row(subject="Kontoauszug 2/2026", hrefs=[])), "menu"),
])
def test_a_list_not_read_whole_stops(seen, said):
    page = Page(areas={"postbox": seen})
    with pytest.raises(site.ListStopped, match=said):
        site._read_area(page, "postbox", {})


@pytest.mark.parametrize("start,again", [(POSTBOX, True), (OBLIGO, False), (ARCHIVE, False)])
def test_an_empty_list_opened_by_its_address_is_read_whole_with_nothing_in_it(start, again):
    """Opened by its own address, a list is under ING's default filter, the
    widest it has, with no search, so its notice that nothing matches shows
    it empty (MelleD, #203)."""
    page = Page(url=start, areas={"postbox": EMPTY})
    area = site._read_area(page, "postbox", {}, again=again)
    assert area["rows"] == [] and area["undated"] == 0
    assert page.gotos == [POSTBOX]


@pytest.mark.parametrize("navigate", [True, False])
def test_the_notice_on_a_list_as_it_stands_is_not_taken_for_an_empty_list(navigate):
    """The list on screen may carry a search or filter of the person's own,
    which ING keeps on a page whose address carries its session id, and a
    filter that finds nothing shows the same notice."""
    page = Page(url=POSTBOX + ";jsessionid=0?3", areas={"postbox": EMPTY})
    if navigate:
        # Only the verified maximum-period refresh can establish emptiness.
        assert site._read_area(page, "postbox", {}, navigate=True, again=True, manual=True)["rows"] == []
        assert len(page.manual_filters) == 1
        assert page.fetched == []
    else:
        with pytest.raises(site.NotShownEmpty, match="only right after this app opens it"):
            site._read_area(page, "postbox", {}, navigate=False)
        assert page.gotos == [] and page.manual_filters == []


def test_a_matched_filter_body_that_never_finishes_stops_the_read(monkeypatch):
    page = Page(areas={"postbox": look(row())})
    page.finish_filter = False
    elapsed = 0

    def wait(ms):
        nonlocal elapsed
        elapsed += ms
        assert elapsed <= 15000

    monkeypatch.setattr(page, "wait_for_timeout", wait)
    monkeypatch.setattr(site, "_time", SimpleNamespace(monotonic=lambda: elapsed / 1000))
    with pytest.raises(site.ListStopped, match="manually filtered list did not finish loading"):
        site._read_area(page, "postbox", just_opened=True, manual=True)
    assert page.listeners == {}
    assert page.gotos == page.fetched == []


@pytest.mark.parametrize("late_filter", [False, True], ids=["default", "late-filter"])
def test_a_replaced_default_list_is_read_unless_the_holder_filtered_it(monkeypatch, late_filter):
    page = Page(areas={"postbox": look(row())})
    page.apply_filter = False
    look_at_rows = site._look

    def replace_during_read(page, scroll):
        page.table_epoch += 1
        page.version += 1
        page.areas["postbox"] = look(row("settled"))
        if late_filter:
            page.maximum_address = page.url
            if "request" in page.listeners:
                page.listeners["request"](Request(page.url, page.main_frame))
        return look_at_rows(page, scroll)

    monkeypatch.setattr(site, "_look", replace_during_read)
    if late_filter:
        with pytest.raises(site.ListStopped, match="changed during the manual read"):
            site._read_area(page, "postbox", just_opened=True, manual=True)
    else:
        area = site._read_area(page, "postbox", just_opened=True, manual=True)
        assert [r["hrefs"] for r in area["rows"]] == [[link("settled")]]
        assert "manual_sample" not in area
    assert page.listeners == {}
    assert page.gotos == page.fetched == []


def test_filter_replaces_an_empty_archive_body_below_a_persistent_header(monkeypatch):
    def archive(page):
        if page.maximum_address != page.url:
            return look(empty=True)
        return look(row(date="31.01.2020", base=ARCHIVE))

    page = Page(url=ARCHIVE, areas={"archive": archive})
    # Like the empty archive in the browser fixture, only the body is replaced.
    persistent = _Count(1, page)
    monkeypatch.setattr(persistent, "element_handle",
                        lambda timeout: SimpleNamespace(evaluate=lambda _: False))
    body = _Count(1, page)

    def locator(selector):
        if selector in (".ibbr-table-wrapper-postbox, .ibbr-table-body",
                        ".ibbr-table-wrapper-postbox .ibbr-table-row", ".ibbr-table-row"):
            return persistent
        if selector == ".ibbr-table-body":
            return body
        if selector.startswith(".ibbr-table-body .ibbr-table-row") and page.maximum_address:
            return body
        return _Count(0, page)

    monkeypatch.setattr(page, "locator", locator)
    area = site._read_area(page, "archive", just_opened=True, manual=True)
    assert [r["date"] for r in area["rows"]] == ["2020-01-31"]
    assert "manual_sample" in area
    assert page.manual_filters == [("archive", "")]
    assert page.gotos == page.fetched == []


def test_each_list_is_opened_by_its_own_address_with_no_session_id():
    """ING keeps a search or filter only for an address that carries the
    session id it adds, so the address a list is opened by carries none."""
    for source, address in site._AREAS.items():
        parts = urlsplit(address)
        assert parts.scheme == "https" and parts.hostname == site.HOST
        assert ";" not in parts.path and not parts.query and not parts.fragment
        assert site._list_area(address) == source


def test_rows_alike_are_told_apart_only_by_their_place():
    page = Page(areas={"postbox": look(row("a"), row("b"), row("c", subject="Kontoauszug 2/2026"))})
    rows = site._read_area(page, "postbox", {})["rows"]
    assert [(r["rank"], r["group"]) for r in rows] == [(0, 2), (1, 2), (0, 1)]
    assert rows[0]["sig"] == rows[1]["sig"] != rows[2]["sig"]


def test_reading_a_list_without_a_known_home_opens_its_plain_address_each_time():
    page = Page(url=OBLIGO, areas={"postbox": look(row())})
    site._read_area(page, "postbox", {}, again=True, manual=True)
    site._read_area(page, "postbox", {}, again=True, manual=True)
    assert page.gotos == [POSTBOX, POSTBOX]
    assert len(page.manual_filters) == 2
    assert page.fetched == []


def test_an_address_that_lands_elsewhere_stops_and_a_sign_in_page_ends_the_session():
    page = Page(url=OBLIGO)
    page.lands[POSTBOX] = OBLIGO
    with pytest.raises(site.ListStopped, match="another page"):
        site._read_area(page, "postbox", {})
    page.lands[POSTBOX] = "https://banking.ing.de/app/login"
    with pytest.raises(site.SessionExpired):
        site._read_area(page, "postbox", {})


def test_without_navigating_only_the_list_on_screen_is_read():
    page = Page(url=OBLIGO, areas={"postbox": look(row())})
    with pytest.raises(site.ListStopped, match="not the Postbox"):
        site._read_area(page, "postbox", {}, navigate=False)
    page.url = POSTBOX
    site._read_area(page, "postbox", {}, navigate=False, scroll=False)
    assert page.gotos == [] and page.looks == [("postbox", False)]
    page.password = True
    with pytest.raises(site.SessionExpired):
        site._read_area(page, "postbox", {}, navigate=False)


# -- a listing ----------------------------------------------------------------

def two_lists():
    return {"postbox": look(row("p1", subject="Kontoauszug 2/2026", date="28.02.2026"),
                            row("p2", kind="Depotauszug", subject="Depotauszug zu Depot 509999999",
                                date="31.12.2025")),
            "archive": look(row("a1", subject="Kontoauszug 1/2025", date="31.01.2025",
                                base=ARCHIVE))}


def test_a_listing_reads_the_postbox_and_then_its_archive():
    page = Page(url=OBLIGO, areas=two_lists())
    rows = site._all_rows(page, {})
    assert [(r["source"], r["client_id"], r["href"], r["date"]) for r in rows] == [
        ("postbox", "postbox", POSTBOX, "2026-02-28"),
        ("postbox", "postbox", POSTBOX, "2025-12-31"),
        ("archive", "archive", ARCHIVE, "2025-01-31")]
    assert page.gotos == [POSTBOX, ARCHIVE]
    assert page.looks == [("postbox", True), ("archive", True)]
    assert (rows[1]["category"], rows[1]["account"]) == (site.SECURITIES, "9999")
    assert rows[1]["title"] == "Depotauszug zu Depot 509999999"
    assert len({r["item_id"] for r in rows}) == 3


def test_a_rows_title_carries_its_type_where_its_subject_does_not_say_it():
    page = Page(areas={"postbox": look(row(kind="Mitteilung", subject="Neue Preise ab Juli")),
                       "archive": EMPTY})
    (only,) = site._all_rows(page, {})
    assert only["title"] == "Mitteilung - Neue Preise ab Juli"
    assert only["category"] == site.MESSAGE


def test_one_listing_serves_a_while_and_another_setting_reads_again(monkeypatch):
    page = Page(areas=two_lists())
    first = site._all_rows(page, {})
    assert site._all_rows(page, {}) is first and len(page.looks) == 2
    site._all_rows(page, {}, fresh=True)
    assert len(page.looks) == 4
    site._all_rows(page, {"include_unread": False})
    assert len(page.looks) == 6
    site._all_rows(page, {"include_unread": True, "read_archive": False})
    assert len(page.looks) == 7 and page.looks[-1][0] == "postbox"
    monkeypatch.setattr(site, "LISTING_SECONDS", 0)
    site._all_rows(page, {"include_unread": True, "read_archive": False})
    assert len(page.looks) == 8


@pytest.mark.parametrize("start", [POSTBOX, POSTBOX + "?3", ARCHIVE])
def test_a_listing_opens_each_list_by_its_address_not_the_view_on_screen(start):
    # The Postbox the person left on screen may hold a search or a filter
    # of their own, and a filtered list is not the whole one.
    page = Page(url=start, areas=two_lists())
    site._all_rows(page, {}, fresh=True)
    assert page.gotos == [POSTBOX, ARCHIVE]


def test_read_archive_false_leaves_the_archive_unopened():
    page = Page(url=OBLIGO, areas=two_lists())
    rows = site._all_rows(page, {"read_archive": False})
    assert {r["source"] for r in rows} == {"postbox"} and ARCHIVE not in page.gotos


def test_diagnose_reads_the_list_on_screen_as_it_stands_and_keeps_nothing():
    page = Page(url=ARCHIVE, areas=two_lists())
    rows = site._all_rows(page, {}, navigate=False)
    assert [r["source"] for r in rows] == ["archive"]
    assert page.gotos == [] and page.looks == [("archive", False)]
    assert "rows" not in site._listing
    page.url = OBLIGO
    with pytest.raises(site.ListStopped, match="not the Postbox"):
        site._all_rows(page, {}, navigate=False)
    page.url, page.password = POSTBOX, True
    with pytest.raises(site.SessionExpired):
        site._all_rows(page, {}, navigate=False)


def test_an_id_names_its_row_within_one_listing_only():
    page = Page(areas=two_lists())
    one = site._all_rows(page, {}, fresh=True)
    two = site._all_rows(page, {}, fresh=True)
    assert [r["sig"] for r in one] == [r["sig"] for r in two]
    assert not {r["item_id"] for r in one} & {r["item_id"] for r in two}


def test_a_list_where_no_row_has_a_date_stops_and_nothing_is_kept():
    page = Page(areas={"postbox": look(row(date="")), "archive": EMPTY})
    with pytest.raises(site.ListStopped, match="date"):
        site._all_rows(page, {})
    assert "rows" not in site._listing


def test_what_a_listing_left_out_is_counted_for_discover_to_say():
    page = Page(areas={
        "postbox": look(row("d1"), row("d2", subject="Kontoauszug 2/2026", date=""),
                        row("d3", subject="Kontoauszug 3/2026", unread=True)),
        "archive": look(row(subject="Kontoauszug 1/2025",
                            hrefs=[link("a", ARCHIVE), link("b", ARCHIVE)]))})
    site._all_rows(page, {"include_unread": False})
    assert site.undated() == 1
    assert site.skipped() == {"unread": 1, "no_link": 0, "unclear": 1, "refused": 0}


def test_documents_come_newest_first_within_the_years_and_kinds_kept():
    page = Page(areas=two_lists())
    assert [r["date"] for r in site.collect_documents(page, config={})] == \
        ["2026-02-28", "2025-12-31", "2025-01-31"]
    assert [r["date"] for r in site.collect_documents(page, keep=lambda y: y == "2025", config={})] == \
        ["2025-12-31", "2025-01-31"]
    assert [r["category"] for r in
            site.collect_documents(page, config={"document_types": [site.SECURITIES]})] == \
        [site.SECURITIES]


@pytest.mark.parametrize("seen", [look(row()), EMPTY, look()])
def test_the_postbox_answers_with_a_table_or_the_words_of_an_empty_one(seen):
    page = Page(url=OBLIGO, areas={"postbox": seen})
    assert site.answers_its_list(page) is True
    assert page.gotos == [POSTBOX]


def test_a_postbox_that_shows_no_list_does_not_answer():
    page = Page(areas={"postbox": look(table=False)})
    with pytest.raises(site.ListStopped):
        site.answers_its_list(page)
    page.password = True
    with pytest.raises(site.SessionExpired):
        site.answers_its_list(page)


def test_a_sign_in_page_on_the_banking_host_is_left_for_the_person():
    page = Page(url="https://banking.ing.de/app/login")
    assert site.goto_documents(page) is False and page.gotos == []


@pytest.mark.parametrize("start", ["about:blank", OBLIGO, "https://www.ing.de/"])
def test_any_other_page_is_sent_to_the_postbox_by_its_address(start):
    page = Page(url=start)
    assert site.goto_documents(page) is True and page.gotos == [POSTBOX]


@pytest.mark.parametrize("start", [POSTBOX, ARCHIVE])
def test_a_postbox_list_on_screen_is_left_as_it_is(start):
    page = Page(url=start)
    assert site.goto_documents(page) is True and page.gotos == []


# -- one document -------------------------------------------------------------

@pytest.mark.parametrize("data", [pdf("d1"), b"PK\x03\x04" + b"\0" * 30])
def test_a_document_comes_back_as_its_bytes(data):
    page = Page(files={link("d1"): file_answer(data)})
    assert site._fetch(page, link("d1")) == data
    assert page.fetched == [link("d1")]


@pytest.mark.parametrize("answer", [
    {"state": "page", "password": True},
    {"state": "status", "status": 401},
    {"state": "status", "status": 403},
    {"state": "elsewhere"},
])
def test_an_answer_of_a_session_signed_out_ends_the_run(answer):
    page = Page(files={link("d1"): answer})
    with pytest.raises(site.SessionExpired):
        site._fetch(page, link("d1"))


@pytest.mark.parametrize("answer,said", [
    ({"state": "status", "status": 500}, "status 500"),
    ({"state": "status", "status": "500"}, "status unknown"),
    ({"state": "moved"}, "another host"),
    ({"state": "refused"}, "not one this app follows"),
    ({"state": "other", "password": False}, "something other"),
    ({"state": "file", "b64": base64.b64encode(b"<html></html>").decode()}, "could not read"),
    ({"state": "file", "b64": "not base64!"}, "could not read"),
    (None, "something other"),
])
def test_any_other_answer_fails_the_document_and_not_the_session(answer, said):
    page = Page(files={link("d1"): answer})
    with pytest.raises(RuntimeError, match=said) as raised:
        site._fetch(page, link("d1"))
    assert not isinstance(raised.value, site.SessionExpired)


def test_an_expired_link_answers_with_a_page_and_no_bytes():
    page = Page(files={link("d1"): {"state": "page", "password": False}})
    assert site._fetch(page, link("d1")) is None
    page.password = True
    with pytest.raises(site.SessionExpired):
        site._fetch(page, link("d1"))


def test_a_fetch_the_browser_did_not_finish_fails_the_document_or_finds_the_session_ended():
    page = Page(files={link("d1"): {"state": "failed"}})
    with pytest.raises(site.FetchFailed, match="could not be fetched") as raised:
        site._fetch(page, link("d1"))
    assert not isinstance(raised.value, site.SessionExpired)
    page.password = True
    with pytest.raises(site.SessionExpired):
        site._fetch(page, link("d1"))


def test_an_answer_over_the_limit_is_refused():
    page = Page(files={link("d1"): RuntimeError(intake.READ_MARK + " of 10 bytes, 20")})
    with pytest.raises(intake.TooLarge):
        site._fetch(page, link("d1"))


def test_a_fetch_the_page_could_not_finish_fails_the_document_or_finds_the_session_ended():
    page = Page(files={link("d1"): RuntimeError("Execution context was destroyed")})
    with pytest.raises(RuntimeError, match="page changed") as raised:
        site._fetch(page, link("d1"))
    assert not isinstance(raised.value, site.SessionExpired)
    page.password = True
    with pytest.raises(site.SessionExpired):
        site._fetch(page, link("d1"))


def test_a_document_is_saved_from_the_link_its_row_shows_now(tmp_path):
    page = Page(areas={"postbox": look(row("d1"))}, files={link("d1"): file_answer(pdf("d1"))})
    expected = site._all_rows(page, {"read_archive": False})[0]["item_id"]
    got = fetch_one(page, tmp_path / "doc.pdf")
    assert (tmp_path / "doc.pdf").read_bytes() == pdf("d1")
    assert got == expected
    assert "rows" not in site._listing


def versioned(page):
    return look(row(hrefs=[f"{POSTBOX}?{page.version}-1.-rows-0-download"]))


def test_a_link_that_answers_with_a_page_is_read_again_from_the_list_opened_afresh(tmp_path):
    page = Page(url=OBLIGO, areas={"postbox": versioned})
    page.files[f"{POSTBOX}?4-1.-rows-0-download"] = file_answer(pdf("d1"))
    assert fetch_one(page, tmp_path / "doc.pdf")
    assert (tmp_path / "doc.pdf").read_bytes() == pdf("d1")
    # The first link comes from the holder's filter and the retry comes
    # from the guarded GET after the holder's reload.
    assert page.fetched == [f"{POSTBOX}?2-1.-rows-0-download", f"{POSTBOX}?4-1.-rows-0-download"]
    assert page.gotos == [POSTBOX]
    assert len(page.manual_filters) == 1
    assert page.list_requests == [{"method": "GET", "url": POSTBOX}]


def test_the_first_download_uses_the_filtered_list_already_on_screen(tmp_path):
    # The holder's confirmed filter supplies the first link without a reload.
    page = Page(url=POSTBOX, areas={"postbox": versioned})
    page.files[f"{POSTBOX}?2-1.-rows-0-download"] = file_answer(pdf("d1"))
    site._all_rows(page, {"read_archive": False}, fresh=True)
    page.gotos.clear()
    assert fetch_one(page, tmp_path / "doc.pdf")
    assert page.gotos == []
    assert len(page.manual_filters) == 1
    assert page.fetched == [f"{POSTBOX}?2-1.-rows-0-download"]


@pytest.mark.parametrize("second_link", ["fresh", "unchanged", "already requested"])
def test_only_the_next_document_needs_a_new_filtered_link(tmp_path, second_link):
    first, second_before, second_after = (link(name) for name in ("a", "b", "c"))
    page = Page(files={href: file_answer(pdf(name))
                       for href, name in ((first, "a"), (second_after, "b"))})

    def listing(page):
        href = second_before
        if page.fetched:
            href = {"fresh": second_after, "unchanged": second_before,
                    "already requested": first}[second_link]
        return look(row(hrefs=[first]), row(hrefs=[href], subject="Kontoauszug 2/2026"))

    page.areas["postbox"] = listing
    config = {"read_archive": False}
    site._all_rows(page, config, fresh=True)
    with site.guarded_download_batch(page, config):
        site.activate_guarded_download_area(page, "postbox", "", config)
        site.download_document(page, "Kontoauszug 1/2026", "2026-01-31", tmp_path / "a.pdf",
                               category=site.ACCOUNT, number_rows=numbered, config=config)
        output = tmp_path / "b.pdf"
        if second_link == "fresh":
            site.download_document(page, "Kontoauszug 2/2026", "2026-01-31", output,
                                   category=site.ACCOUNT, number_rows=numbered, config=config)
            assert page.fetched == [first, second_after]
            assert output.read_bytes() == pdf("b")
        else:
            match = "new download link" if second_link == "unchanged" else "already requested"
            with pytest.raises(site.ListStopped, match=match):
                site.download_document(page, "Kontoauszug 2/2026", "2026-01-31", output,
                                       category=site.ACCOUNT, number_rows=numbered, config=config)
            assert page.fetched == [first] and not output.exists()
        assert (tmp_path / "a.pdf").read_bytes() == pdf("a")
    assert len(page.manual_filters) == 1
    assert page.gotos == [POSTBOX]
    assert page.list_requests == [{"method": "GET", "url": POSTBOX}]


def test_a_filtered_download_does_not_request_the_account_callback_again(tmp_path, monkeypatch):
    from test_account_tabs import MIA, OWN, TabbedBank, statement, whose

    monkeypatch.setattr(site, "_home", site._home.copy())
    site.remember_home("")
    page = TabbedBank(accounts=(OWN, MIA))
    page.by_account[MIA]["postbox"] = [statement("a", 1), statement("b", 2)]
    goto = page.goto

    def stay_at_callback(address, **kwargs):
        response = goto(address, **kwargs)
        if page.tab_gotos and address == page.tab_gotos[-1]:
            page.url = address
        return response

    monkeypatch.setattr(page, "goto", stay_at_callback)
    config = {"read_archive": False}
    site._all_rows(page, config, fresh=True)
    callback, = page.tab_gotos
    assert page.url == callback

    def download(month):
        return site.download_document(page, f"Kontoauszug {month:02d}/2026",
                                      f"2026-{month:02d}-28", tmp_path / f"{month}.pdf",
                                      tab=MIA, category=site.ACCOUNT,
                                      number_rows=numbered, config=config)

    with site.guarded_download_batch(page, config):
        site.activate_guarded_download_area(page, "postbox", MIA, config)
        assert download(1)
        with pytest.raises(site.ListStopped, match="Apply the maximum-period filter again"):
            download(2)

    assert whose((tmp_path / "1.pdf").read_bytes()) == "a"
    assert not (tmp_path / "2.pdf").exists()
    assert page.tab_gotos == [callback]
    assert page.manual_gets == page.list_requests == []
    assert page.fetched == ["a"]


@pytest.mark.parametrize("when", ["holder reload", "guarded replay", "refused document"])
def test_a_session_that_ends_during_filtered_refresh_stops_as_signed_out(tmp_path, monkeypatch, when):
    first, second = link("a"), link("b")
    refused = when == "refused document"
    page = Page(areas={"postbox": look(row("a"), row("b", subject="Kontoauszug 2/2026"))},
                files={first: {"state": "status", "status": 403} if refused else file_answer(pdf("a")),
                       second: file_answer(pdf("b"))})
    config = {"read_archive": False}
    site._all_rows(page, config, fresh=True)
    goto = page.goto

    def sign_out_on_replay(address, **kwargs):
        response = goto(address, **kwargs)
        page.password = True
        return response

    def sign_out_on_reload(state, timeout):
        page.password = True

    if when == "holder reload":
        monkeypatch.setattr(page, "wait_for_load_state", sign_out_on_reload)
    else:
        monkeypatch.setattr(page, "goto", sign_out_on_replay)

    def download(month):
        return site.download_document(page, f"Kontoauszug {month}/2026", "2026-01-31",
                                      tmp_path / f"{month}.pdf", category=site.ACCOUNT,
                                      number_rows=numbered, config=config)

    with site.guarded_download_batch(page, config):
        site.activate_guarded_download_area(page, "postbox", "", config)
        if not refused:
            assert download(1)
        with pytest.raises(site.SessionExpired, match="sign-in page"):
            download(1 if refused else 2)
    assert page.manual_gets == [POSTBOX]
    assert len(page.list_requests) == (0 if when == "holder reload" else 1)
    assert len(page.fetched) == 1
    assert sorted(p.name for p in tmp_path.glob("*.pdf")) == ([] if refused else ["1.pdf"])


@pytest.mark.parametrize("when", ["holder redirect", "replay redirect",
                                  "holder sign-in page", "replay sign-in page"])
def test_a_sign_out_without_the_list_during_refresh_stops_as_signed_out(tmp_path, monkeypatch, when):
    page = Page(areas={"postbox": look(row("a"), row("b", subject="Kontoauszug 2/2026"))},
                files={link("a"): file_answer(pdf("a"))})
    config = {"read_archive": False}
    site._all_rows(page, config, fresh=True)
    sign_in = "https://access.ing.de/delogin/w/login"

    def no_table():
        # A 200 sign-in page at the same address: no Postbox table or filter.
        page.password, page.maximum_address = True, None
        monkeypatch.setattr(site, "_list_element", lambda _page: None)

    goto = page.goto

    def replay(address, **kwargs):
        response = goto(address, **kwargs)
        no_table()
        return response

    observe = page.expect_response

    @contextmanager
    def redirected(matching, timeout):
        with observe(matching, timeout) as pending:
            yield pending
        pending.value.status = 302
        pending.value.headers["location"] = sign_in

    if when == "holder redirect":
        monkeypatch.setattr(page, "expect_response", redirected)
    elif when == "replay redirect":
        page.refresh_status, page.refresh_location = 302, sign_in
    elif when == "holder sign-in page":
        monkeypatch.setattr(page, "wait_for_load_state", lambda state, timeout: no_table())
    else:
        monkeypatch.setattr(page, "goto", replay)

    def download(month):
        return site.download_document(page, f"Kontoauszug {month}/2026", "2026-01-31",
                                      tmp_path / f"{month}.pdf", category=site.ACCOUNT,
                                      number_rows=numbered, config=config)

    with site.guarded_download_batch(page, config):
        site.activate_guarded_download_area(page, "postbox", "", config)
        assert download(1)
        with pytest.raises(site.SessionExpired, match="sign-in page"):
            download(2)
    assert not (tmp_path / "2.pdf").exists()


def test_a_child_that_lands_on_another_query_can_still_refresh(tmp_path, monkeypatch):
    from test_account_tabs import MIA, OWN, TabbedBank, statement, whose

    monkeypatch.setattr(site, "_home", site._home.copy())
    site.remember_home("")
    page = TabbedBank(accounts=(OWN, MIA))
    page.by_account[MIA]["postbox"] = [statement("a", 1), statement("b", 2)]
    landed = POSTBOX + "?17"
    goto = page.goto

    def land_elsewhere(address, **kwargs):
        response = goto(address, **kwargs)
        if page.tab_gotos and address == page.tab_gotos[-1]:
            page.url = landed
        return response

    monkeypatch.setattr(page, "goto", land_elsewhere)
    config = {"read_archive": False}
    site._all_rows(page, config, fresh=True)
    with site.guarded_download_batch(page, config):
        site.activate_guarded_download_area(page, "postbox", MIA, config)
        for month in (1, 2):
            assert site.download_document(page, f"Kontoauszug {month:02d}/2026",
                                          f"2026-{month:02d}-28", tmp_path / f"{month}.pdf",
                                          tab=MIA, category=site.ACCOUNT,
                                          number_rows=numbered, config=config)
    assert [whose((tmp_path / f"{m}.pdf").read_bytes()) for m in (1, 2)] == ["a", "b"]
    assert page.manual_gets == [landed]
    assert page.list_requests == [{"method": "GET", "url": landed}]


@pytest.mark.parametrize("failure", [None, "reordered", "shortened", "redirect",
                                     "refused", "unexpected answer", "foreign host",
                                     "POST", "body", "changed query"])
def test_filtered_downloads_reuse_only_the_confirmed_get(tmp_path, failure):
    address = POSTBOX + "?x=filtered%2Dlist&x=second"
    subjects = [f"Kontoauszug {n}/2026" for n in (1, 2, 3)]

    def listing(page):
        rows = [row(subject=subject, hrefs=[f"{POSTBOX}?{page.version}-1.-rows-{n}-download"])
                for n, subject in enumerate(subjects)]
        return look(*(rows[::-1] if failure == "reordered" and page.list_requests else rows))

    page = Page(areas={"postbox": listing})
    page.lands[POSTBOX] = address
    # Respond to any synthetic PDF link. The requested version is checked below.
    page.files = {f"{POSTBOX}?{version}-1.-rows-{n}-download": file_answer(pdf(str(n)))
                  for version in range(1, 10) for n in range(3)}
    config = {"read_archive": False}
    site._all_rows(page, config, fresh=True)
    page.refresh_shortened = failure == "shortened"
    if failure in ("redirect", "refused"):
        page.refresh_status = 302 if failure == "redirect" else 403
    if failure == "unexpected answer":
        page.refresh_content_type = "text/xml"
    page.refresh_request = {
        "foreign host": {"url": address.replace("banking.ing.de", "elsewhere.example")},
        "POST": {"method": "POST"},
        "body": {"hasPostData": True},
        "changed query": {"url": address + "&extra=1"},
    }.get(failure, {})

    def download(n):
        return site.download_document(page, subjects[n], "2026-01-31", tmp_path / f"{n}.pdf",
                                      category=site.ACCOUNT, number_rows=numbered, config=config)

    with site.guarded_download_batch(page, config):
        site.activate_guarded_download_area(page, "postbox", "", config)
        assert download(0)
        first_version = page.version
        if failure is None:
            assert download(1) and download(2)
        else:
            with pytest.raises(site.ListStopped):
                download(1)
            assert not (tmp_path / "1.pdf").exists()

    assert page.manual_filters == [("postbox", "")]
    assert page.manual_gets == [address]
    accepted = 2 if failure is None else 0 if page.refresh_request else 1
    assert page.list_requests == [{"method": "GET", "url": address}] * accepted
    if failure in ("redirect", "refused", "unexpected answer"):
        # Only the holder's reload reached the page after the first download.
        assert page.version == first_version + 1
    assert len(page.fetched) == (3 if failure is None else 1)
    assert len(set(page.fetched)) == len(page.fetched)
    assert "rows" not in site._listing


def test_the_optional_filter_wait_gives_the_holder_fifteen_seconds(monkeypatch):
    page = Page(areas={"postbox": look(row())})
    original = page.expect_response

    def expect_response(matching, timeout):
        assert timeout == 15000
        return original(matching, timeout)

    monkeypatch.setattr(page, "expect_response", expect_response)
    assert site._read_area(page, "postbox", just_opened=True, manual=True)["rows"]


def test_a_document_that_twice_answers_with_a_page_fails_and_saves_nothing(tmp_path):
    page = Page(url=OBLIGO, areas={"postbox": versioned})
    with pytest.raises(RuntimeError, match="page instead of the document"):
        fetch_one(page, tmp_path / "doc.pdf")
    assert not (tmp_path / "doc.pdf").exists() and len(page.fetched) == 2


def test_a_document_over_the_limit_saves_nothing(tmp_path):
    page = Page(areas={"postbox": look(row("d1"))},
                files={link("d1"): RuntimeError(intake.READ_MARK + " of 10 bytes, 20")})
    assert fetch_one(page, tmp_path / "doc.pdf") == ""
    assert not (tmp_path / "doc.pdf").exists()


def test_documents_alike_are_each_saved_from_their_own_row(tmp_path):
    page = Page(areas={"postbox": look(row("a"), row("b"))},
                files={link("a"): file_answer(pdf("a")), link("b"): file_answer(pdf("b"))})
    for n, name in enumerate("ab"):
        fetch_one(page, tmp_path / f"{name}.pdf", occurrence=n, twins=2)
        assert (tmp_path / f"{name}.pdf").read_bytes() == pdf(name)


def test_a_list_showing_another_number_of_documents_alike_is_not_guessed_at(tmp_path):
    page = Page(areas={"postbox": look(row("a"), row("b"))},
                files={link("a"): file_answer(pdf("a")), link("b"): file_answer(pdf("b"))})
    site._all_rows(page, {"read_archive": False}, fresh=True)
    page.areas["postbox"] = look(row("a"), row("b"), row("c"))
    with pytest.raises(site.ListStopped, match="filtered list changed"):
        fetch_one(page, tmp_path / "doc.pdf", twins=2)
    assert page.fetched == []
    assert not (tmp_path / "doc.pdf").exists()


def test_a_document_marked_unread_since_the_listing_is_left_alone(tmp_path):
    page = Page(areas={"postbox": look(row("d1"))}, files={link("d1"): file_answer(pdf("d1"))})
    site._all_rows(page, {"read_archive": False, "include_unread": False}, fresh=True)
    page.areas["postbox"] = look(row("d1", unread=True))
    with pytest.raises(site.ListStopped, match="filtered list changed"):
        fetch_one(page, tmp_path / "doc.pdf",
                  config={"read_archive": False, "include_unread": False})
    assert page.fetched == []
    assert not (tmp_path / "doc.pdf").exists()


@pytest.mark.parametrize("title,since", [
    ("Kontoauszug 9/2026", None),                                      # never listed
    ("Kontoauszug 1/2026", look(row("d2", subject="Kontoauszug 2/2026"))),   # gone since
])
def test_a_document_the_list_does_not_show_is_not_fetched(tmp_path, title, since):
    page = Page(areas={"postbox": look(row("d1"))}, files={link("d1"): file_answer(pdf("d1"))})
    site._all_rows(page, {"read_archive": False}, fresh=True)
    if since:
        page.areas["postbox"] = since
    if since:
        with pytest.raises(site.ListStopped, match="filtered list changed"):
            fetch_one(page, tmp_path / "doc.pdf", title=title)
    else:
        with pytest.raises(RuntimeError, match="no longer lists"):
            fetch_one(page, tmp_path / "doc.pdf", title=title)
    assert page.fetched == []
    assert not (tmp_path / "doc.pdf").exists()


# -- what the page is asked to do ----------------------------------------------

def test_a_document_is_fetched_with_a_plain_get_from_the_tabs_own_host():
    js = site._FETCH_JS
    assert 'method: "GET"' in js and 'mode: "same-origin"' in js
    assert 'credentials: "same-origin"' in js and "location.hostname !== host" in js
    for verb in ("POST", "PUT", "PATCH", "DELETE"):
        assert verb not in js, verb
    assert "ppRead(r)" in js and ".arrayBuffer(" not in js


def test_nothing_on_the_page_is_pressed_typed_into_or_changed():
    src = inspect.getsource(site)
    for word in (".click(", ".submit(", "dispatchEvent", ".fill(", ".press(", ".tap(",
                 ".dblclick(", ".check(", ".select_option(", ".set_input_files(",
                 ".dispatch_event(", ".type("):
        assert word not in src, word
    for js in (site._ROWS_JS, site._POSTBOX_CENSUS_JS, site._FETCH_JS, site._TABS_JS,
               site._PERIOD_JS):
        for word in ("click", "submit", "focus(", "innerHTML", ".remove(", ".value =",
                     "setAttribute", "classList.add", "classList.remove"):
            assert word not in js, word


class _ClosedTab:
    """A tab the holder closed: it still says its last address, and every
    question put to the page itself fails."""

    def __init__(self, url):
        self.url = url

    def locator(self, _selector):
        raise RuntimeError("Target page, context or browser has been closed")


class _CountedPage:
    def __init__(self, url, passwords):
        self.url, self._passwords = url, passwords

    def locator(self, _selector):
        page = self

        class _L:
            def count(self):
                return page._passwords
        return _L()


@pytest.mark.parametrize("page, signed_out", [
    (_ClosedTab(POSTBOX), False),
    (_ClosedTab("chrome-error://chromewebdata/"), False),
    (_CountedPage("chrome-error://chromewebdata/", 1), False),
    (_CountedPage(POSTBOX, 0), False),
    (_CountedPage("https://example.com/", 0), False),
    (_CountedPage("https://access.ing.de/delogin/w/login", 0), True),
    (_CountedPage("https://banking.ing.de/app/logout", 0), True),
    (_CountedPage(POSTBOX, 1), True),
])
def test_a_refresh_calls_a_session_ended_only_on_evidence_of_sign_in(page, signed_out):
    """A closed or crashed tab, the browser's own error page or another
    site says nothing of the session: the refresh stays a stopped list and
    is not reported as a sign-out (review)."""
    assert site._refresh_shows_sign_in(page) is signed_out


def test_a_tab_closed_during_the_holder_reload_stops_the_list_not_the_session(tmp_path, monkeypatch):
    page = Page(areas={"postbox": look(row("a"), row("b", subject="Kontoauszug 2/2026"))},
                files={link("a"): file_answer(pdf("a"))})
    config = {"read_archive": False}
    site._all_rows(page, config, fresh=True)

    @contextmanager
    def closed(matching, timeout):
        monkeypatch.setattr(page, "locator", _ClosedTab(POSTBOX).locator)
        raise RuntimeError("Target page, context or browser has been closed")
        yield  # pragma: no cover

    def download(month):
        return site.download_document(page, f"Kontoauszug {month}/2026", "2026-01-31",
                                      tmp_path / f"{month}.pdf", category=site.ACCOUNT,
                                      number_rows=numbered, config=config)

    with site.guarded_download_batch(page, config):
        site.activate_guarded_download_area(page, "postbox", "", config)
        assert download(1)
        monkeypatch.setattr(page, "expect_response", closed)
        with pytest.raises(site.ListStopped) as stopped:
            download(2)
    assert not isinstance(stopped.value, site.SessionExpired)
    assert not (tmp_path / "2.pdf").exists()
