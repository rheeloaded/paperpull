"""ING's account tabs (#169) read by the real page scripts in a real browser.

A made-up Postbox, laid out as MelleD's recordings show it: one box above
the list whose children are all links, one per account, each to the list's
own page with an opaque query value, the selected one a link too. Every
name, subject and date here is invented, and no request leaves the machine.
"""
import io
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from pypdf import PdfWriter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import ing_site as site
from supervised_page import FIELDS
from paperpull_core import redact

pw_api = pytest.importorskip("playwright.sync_api")

ARGS = ["--disable-extensions", "--disable-sync", "--no-first-run",
        "--disable-background-networking", "--disable-component-update",
        "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND"]

ACCOUNTS = ["Alex Muster", "Mia Muster", "Leo Muster"]
DOCS = {0: [("Kontoauszug", "Kontoauszug 01/2031", "31.01.2031")],
        1: [("Kontoauszug", "Kontoauszug 02/2031", "28.02.2031"),
            ("Steuerbescheinigung", "Jahressteuerbescheinigung 2030", "15.02.2031")],
        2: [], 3: []}


def pdf_of(name: str) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842)
    writer.add_metadata({"/Subject": "document %s" % name})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue().ljust(4000, b" ")


class Site:
    """What the made-up Postbox shows. `mark` is how the selected tab is
    marked, `bar` how the tab bar is built."""

    def __init__(self):
        self.mark = "class"
        self.bar = "links"
        self.requests = []
        self.accounts = list(ACCOUNTS)
        # ING's section switch drawn as same-path links (OberstK, #169),
        # "before" or "after" the account tabs, and how many such boxes.
        self.sections = None
        self.section_labels = ["Post-Box", "Benachrichtigungen"]
        self.section_boxes = 1
        self.sections_on_child = True
        self.pills_on_child = True
        # How the switch marks its first link, "class" or "none" as
        # OberstK's 0.72.0 failure file counted it. A label is raw markup,
        # so it may carry a visually hidden span (HIDDEN).
        self.section_mark = "class"
        # Markup drawn above the account tabs as it stands, ING's function
        # panel say (OberstK, #169), with "%d" for the page's version.
        self.above = ""

    def switch(self, version):
        links = "".join('<a class="btn%s" href="/app/postbox/postbox?x=s%d-%d">%s</a>' % (
            " btn--active" if n == 0 and self.section_mark == "class" else "", n + 1, version,
            label)
            for n, label in enumerate(self.section_labels))
        return '<div class="sub">%s</div>' % links * self.section_boxes

    def tab(self, i, selected, version):
        label = self.accounts[i]
        href = "/app/postbox/postbox?x=t%d-%d" % (version, i)
        if self.mark == "class":
            return '<a class="pill%s" href="%s">%s</a>' % (
                " pill--active" if selected else "", href, label)
        if self.mark == "aria-selected":
            return '<a class="pill" aria-selected="%s" href="%s">%s</a>' % (
                "true" if selected else "false", href, label)
        if self.mark == "aria-current":
            return '<a class="pill"%s href="%s">%s</a>' % (
                ' aria-current="page"' if selected else "", href, label)
        if self.mark == "superset":
            return '<a class="pill%s" href="%s">%s</a>' % (
                " filled" if selected else "", href, label)
        return '<a class="pill" href="%s">%s</a>' % (href, label)

    def page(self, account, version):
        tabs = "".join(self.tab(i, i == account, version) for i in range(len(self.accounts)))
        if account and not self.pills_on_child:
            bar = ""
        elif self.bar == "links":
            bar = '<div class="box" id="b1"><div class="pills">%s</div></div>' % tabs
        elif self.bar == "two":
            bar = ('<div class="box"><div class="pills">%s</div></div>'
                   '<div class="box"><div class="pills">%s</div></div>') % (tabs, tabs)
        elif self.bar == "ing-buttons":
            # The account tabs drawn the way ING draws its section switch,
            # as ing-button elements with an href, no link among them.
            bar = '<div class="box"><span slot="primary">%s</span></div>' % "".join(
                '<ing-button role="link" href="./postbox?x=t%d-%d" tabindex="0">%s</ing-button>'
                % (version, i, self.accounts[i]) for i in range(len(self.accounts)))
        elif self.bar == "with-a-button":
            bar = '<div class="box"><div class="pills">%s<button>+</button></div></div>' % tabs
        else:
            bar = ""
        if self.above:
            bar = self.above.replace("%d", str(version)) + bar
        if self.sections and (self.sections_on_child or not account):
            bar = (self.switch(version) + bar if self.sections == "before"
                   else bar + self.switch(version))
        rows = "".join(
            '<div class="ibbr-table-row"><div class="postbox-grid-left"><span>%s</span></div>'
            '<div class="postbox-grid-description">%s</div>'
            '<div class="postbox-grid-right">%s</div>'
            '<a href="/app/postbox/postbox?x=d%d-%d-%d">Download</a></div>'
            % (kind, subject, date, version, account, n)
            for n, (kind, subject, date) in enumerate(DOCS[account]))
        notice = "" if rows else "Zu Ihrer Suche können keine Dokumente angezeigt werden"
        # These original tests exercise tab navigation and row parsing, not
        # the holder's filter response. The fixture supplies a maximum-filter
        # list; the real response observer is tested in the supervised browser suite.
        fields = "".join('<input name="%s" value="%s">' % item for item in FIELDS.items())
        return ('<html><body><nav><a href="/app/obligo">Meine Konten</a>'
                '<a href="/app/postbox/postbox_archiv">Archiv</a></nav><main>%s%s'
                '<div class="ibbr-table-wrapper-postbox">%s%s</div></main>'
                '<script>window.clicked = false; document.addEventListener("click",'
                ' () => { window.clicked = true; }, true);</script></body></html>'
                % (fields, bar, rows, notice))


@pytest.fixture(scope="module")
def browser():
    """One Chromium for the whole file. Each test has a context of its own,
    which holds its pages, cookies, storage and routes, so no test sees
    another's."""
    with pw_api.sync_playwright() as driver:
        started = driver.chromium.launch(headless=True, args=ARGS)
        yield started
        started.close()


@pytest.fixture
def bank(browser, monkeypatch):
    monkeypatch.setattr(redact, "_PRIVATE_WORDS", [])
    # Every page here is whole as it loads and none draws on a timer. So the
    # pause between two looks at the rows is short, with as many looks as
    # ever, three alike for a list and sixteen for an empty one, and so is
    # the one long wait the app makes after each page it opens, 1.5 or 2.5
    # seconds. A wait of 500 ms or less keeps its length.
    monkeypatch.setitem(site._READING, "pause", 10)
    pause = pw_api.Page.wait_for_timeout
    monkeypatch.setattr(pw_api.Page, "wait_for_timeout",
                        lambda page, ms: pause(page, ms if ms <= 500 else 50))
    made = Site()
    state = {"version": 0}
    # These tests exercise account traversal with the default range.
    def read_default(page, tab, source, *, required, scroll):
        return None, site._look(page, scroll)

    monkeypatch.setattr(site, "_manual_refresh", read_default)
    context = browser.new_context(service_workers="block")

    def answer(route):
        url = urlsplit(route.request.url)
        made.requests.append((route.request.method, route.request.url))
        x = (parse_qs(url.query).get("x") or [""])[0]
        if url.path == "/app/postbox/postbox" and x.startswith("d"):
            _version, account, n = (int(v) for v in x[1:].split("-"))
            route.fulfill(content_type="application/pdf",
                          body=pdf_of("acct%ddoc%d" % (account, n)))
        elif url.path == "/app/postbox/postbox":
            # A section link followed opens a fourth, empty list.
            account = (int(x.split("-")[1]) if x.startswith("t")
                       else 3 if x.startswith("s") else 0)
            state["version"] += 1
            route.fulfill(content_type="text/html; charset=utf-8",
                          body=made.page(account, state["version"]))
        else:
            route.fulfill(status=404, content_type="text/plain", body="not found")

    context.route("**/*", answer)
    page = context.new_page()
    page.goto(site.URLS["documents"])
    made.tab_page = page
    site.remember_home("")
    site._listing.clear()
    try:
        yield made
    finally:
        site.remember_home("")
        site._listing.clear()
        context.close()


def listing(bank):
    return site._all_rows(bank.tab_page, {"read_archive": False}, fresh=True)


def download_child(bank, out, numbered):
    return site.download_document(bank.tab_page, "Kontoauszug 02/2031", "2031-02-28", out,
                                  category=site.ACCOUNT, number_rows=numbered,
                                  config={"read_archive": False}, tab="Mia Muster")


@pytest.mark.parametrize("mark", ["class", "aria-selected", "aria-current", "superset"])
def test_each_accounts_rows_are_read_behind_its_own_tab(bank, mark):
    bank.mark = mark
    rows = listing(bank)
    by_tab = {}
    for r in rows:
        by_tab.setdefault(r["tab"], []).append(r["title"])
    assert by_tab == {"": ["Kontoauszug 01/2031"],
                      "Mia Muster": ["Kontoauszug 02/2031",
                                     "Jahressteuerbescheinigung 2030"]}
    assert {r["account_folder"] for r in rows} == {"", "Mia Muster"}
    assert site.accounts_read() == [1, 2, 0]
    assert bank.tab_page.evaluate("window.clicked") is False
    assert all(method == "GET" for method, _url in bank.requests)


def test_a_childs_document_is_fetched_from_its_own_tab(bank, tmp_path):
    rows = listing(bank)
    mia = [r for r in rows if r["tab"] == "Mia Muster" and r["title"] == "Kontoauszug 02/2031"]
    assert len(mia) == 1
    out = tmp_path / "doc.pdf"

    def numbered(listed):
        seen, numbers = {}, []
        for r in listed:
            k = (r["title"], r["date"], r["account"], r["tab"], site.filed_category(r))
            numbers.append((seen.get(k, 0), True))
            seen[k] = seen.get(k, 0) + 1
        return numbers

    saved = download_child(bank, out, numbered)
    assert saved and b"document acct1doc0" in out.read_bytes()
    assert bank.tab_page.evaluate("window.clicked") is False


def test_tabs_whose_selected_one_cannot_be_told_leave_only_the_home_account_read(bank):
    bank.mark = "none"
    assert {r["tab"] for r in listing(bank)} == {""}
    assert site.tabs_not_read() == ["which account tab is selected cannot be told"]
    assert not any("x=t" in url for _m, url in bank.requests)


def test_two_tab_bars_leave_only_the_home_account_read(bank):
    bank.bar = "two"
    assert {r["tab"] for r in listing(bank)} == {""}
    assert site.tabs_not_read() == ["the Postbox shows more than one row of account tabs"]


def test_a_postbox_with_no_tab_bar_reads_as_it_always_did(bank):
    bank.bar = "none"
    rows = listing(bank)
    assert [(r["title"], r["tab"], r["account_folder"]) for r in rows] == \
        [("Kontoauszug 01/2031", "", "")]
    assert site.accounts_read() == [1]


def test_a_box_of_tabs_with_another_control_is_not_read_as_tabs_and_is_counted(bank):
    bank.bar = "with-a-button"
    rows = listing(bank)
    assert {r["tab"] for r in rows} == {""}
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_bars"] == 0 and census["account_tab_boxes_not_read"] == 1


def test_diagnose_counts_the_tabs_by_number_only(bank):
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_bars"] == 1 and census["account_tabs"] == 3
    assert census["account_tabs_marked"] == 1 and census["account_tab_selected_told"] is True
    assert not any(name.split()[0] in str(census) for name in ACCOUNTS)


# -- ING's section switch is not a row of account tabs (OberstK, #169) ----------------

def section_followed(bank) -> bool:
    return any("x=s" in url for _m, url in bank.requests)


def every_account_read(bank):
    rows = listing(bank)
    assert {r["tab"] for r in rows} == {"", "Mia Muster"}
    assert site.accounts_read() == [1, 2, 0]
    assert site.tabs_not_read() == []
    assert not section_followed(bank)
    assert bank.tab_page.evaluate("window.clicked") is False
    assert all(method == "GET" for method, _url in bank.requests)


@pytest.mark.parametrize("place", ["before", "after"])
def test_a_section_switch_beside_the_account_tabs_leaves_every_account_read(bank, place):
    bank.sections = place
    every_account_read(bank)


def test_a_switch_of_three_sections_beside_the_account_tabs_leaves_every_account_read(bank):
    bank.sections = "before"
    bank.section_labels = ["Post-Box", "Benachrichtigungen", "Archiv"]
    every_account_read(bank)


def test_a_postbox_of_one_account_with_a_section_switch_reads_only_that_account(bank):
    bank.accounts = ["Alex Muster"]
    bank.sections = "before"
    rows = listing(bank)
    assert [(r["title"], r["tab"], r["account_folder"]) for r in rows] == \
        [("Kontoauszug 01/2031", "", "")]
    assert site.accounts_read() == [1]
    assert site.tabs_not_read() == []
    assert not section_followed(bank)


@pytest.mark.parametrize("word", ["post-box", "POSTBOX", "Postfach", "Nachrichten", "Archiv",
                                  "benachrichtigungen", "Benachrichtigungen (3)",
                                  "Benachrichtigungen 3", "Post-Box ausgewählt",
                                  "Post‑Box", "Post­Box"])
def test_each_section_word_matched_whole_in_any_case_drops_its_row(bank, word):
    bank.sections = "before"
    bank.section_labels = [word, word]
    every_account_read(bank)


def test_a_row_of_a_name_and_a_section_word_is_no_account_bar(bank):
    bank.bar = "none"
    bank.sections = "before"
    bank.section_labels = ["Alex Muster", "Archiv"]
    rows = listing(bank)
    assert [(r["tab"], r["account_folder"]) for r in rows] == [("", "")]
    # The name beside the section word is not read, and that is said.
    assert site.tabs_not_read() == [
        "a row of account tabs also holds a link to a Postbox section"]
    assert not section_followed(bank)
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_section_bars"] == 1
    assert census["account_tab_section_bars_with_names"] == 1


def test_two_account_bars_beside_a_section_switch_still_leave_only_home_read(bank):
    bank.bar = "two"
    bank.sections = "before"
    assert {r["tab"] for r in listing(bank)} == {""}
    assert site.tabs_not_read() == ["the Postbox shows more than one row of account tabs"]
    assert not any("x=t" in url for _m, url in bank.requests) and not section_followed(bank)


def test_unmarked_tabs_beside_a_section_switch_say_the_selected_one_is_not_told(bank):
    bank.mark = "none"
    bank.sections = "before"
    assert {r["tab"] for r in listing(bank)} == {""}
    assert site.tabs_not_read() == ["which account tab is selected cannot be told"]


def test_a_link_to_add_an_account_beside_a_section_switch_is_refused(bank):
    bank.accounts = ACCOUNTS + ["Konto hinzufügen"]
    bank.sections = "before"
    assert {r["tab"] for r in listing(bank)} == {""}
    assert site.tabs_not_read() == ["the account tabs hold a link that is not an account's"]


def test_tabs_with_a_button_beside_a_section_switch_are_not_read_as_tabs(bank):
    bank.bar = "with-a-button"
    bank.sections = "before"
    assert {r["tab"] for r in listing(bank)} == {""}
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_bars"] == 0 and census["account_tab_boxes_not_read"] == 1
    assert census["account_tab_section_bars"] == 1


def test_a_section_switch_on_the_home_page_only_does_not_stop_a_childs_list(bank):
    bank.sections = "before"
    bank.sections_on_child = False
    every_account_read(bank)


def test_a_childs_page_with_the_switch_and_no_account_tabs_stops_that_list(bank):
    bank.sections = "before"
    bank.pills_on_child = False
    with pytest.raises(site.ListStopped, match="no longer shows the account tabs"):
        listing(bank)
    assert not section_followed(bank)


def test_a_childs_document_is_fetched_from_its_tab_beside_a_section_switch(bank, tmp_path):
    bank.sections = "before"
    listing(bank)
    out = tmp_path / "doc.pdf"

    def numbered(listed):
        seen, numbers = {}, []
        for r in listed:
            k = (r["title"], r["date"], r["account"], r["tab"], site.filed_category(r))
            numbers.append((seen.get(k, 0), True))
            seen[k] = seen.get(k, 0) + 1
        return numbers

    saved = download_child(bank, out, numbered)
    assert saved and b"document acct1doc0" in out.read_bytes()
    assert not section_followed(bank)
    assert bank.tab_page.evaluate("window.clicked") is False
    assert all(method == "GET" for method, _url in bank.requests)


def test_diagnose_counts_the_section_switch_by_number_only(bank):
    bank.sections = "before"
    bank.tab_page.goto(site.URLS["documents"])
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_bars"] == 1 and census["account_tab_section_bars"] == 1
    assert census["account_tab_links_per_bar"] == [3]
    assert census["account_tab_marked_per_bar"] == [1]
    assert census["account_tabs"] == 3 and census["account_tab_selected_told"] is True
    text = str(census)
    for word in ACCOUNTS + ["Post-Box", "Benachrichtigungen", "Muster", "x=s", "x=t", "/app"]:
        assert word not in text


def test_thirty_section_boxes_are_counted_within_the_census_limit(bank):
    bank.sections = "before"
    bank.section_boxes = 30
    bank.tab_page.goto(site.URLS["documents"])
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_bars"] == 1
    assert 0 < census["account_tab_section_bars"] <= site._CENSUS_LIMIT
    assert {r["tab"] for r in listing(bank)} == {"", "Mia Muster"}


def test_the_nav_archive_link_is_never_a_bar_or_a_section(bank):
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_bars"] == 1
    assert census.get("account_tab_section_bars", 0) == 0
    assert census["account_tab_boxes_not_read"] == 0


# -- a section switch whose labels hold more than the word (OberstK, #169) -------------

# A span drawn for screen readers only, clipped but rendered, so innerText
# reads its words. SQUEEZED is drawn inline, so no space comes before it.
HIDDEN = ('<span style="position:absolute;width:1px;height:1px;overflow:hidden;'
          'clip:rect(0 0 0 0);white-space:nowrap">%s</span>')
SQUEEZED = ('<span style="display:inline-block;width:1px;height:1px;overflow:hidden;'
            'clip-path:inset(50%%);white-space:nowrap">%s</span>')
OBERSTK = ["2 Post-Box", "Ungelesene Benachrichtigungen"]
VARIANTS = ["2 Post-Box", "Ungelesene Benachrichtigungen", "Post-Box" + HIDDEN % " aktuelle Seite",
            "Post\u2013Box", "Postbox Archiv", "Post-Box Archiv", "POST-BOX ARCHIV"]


def test_oberstks_unmarked_switch_beside_the_account_tabs_leaves_every_account_read(bank):
    bank.sections = "before"
    bank.section_mark = "none"
    bank.section_labels = list(OBERSTK)
    every_account_read(bank)


def test_oberstks_page_is_counted_with_its_switch_dropped(bank):
    bank.sections = "before"
    bank.section_mark = "none"
    bank.section_labels = list(OBERSTK)
    bank.tab_page.goto(site.URLS["documents"])
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_section_bars"] == 1 and census["account_tab_bars"] == 1
    assert census["account_tab_links_per_bar"] == [3]
    assert census["account_tab_marked_per_bar"] == [1]
    assert census["account_tab_section_labels_per_bar"] == [2, 0]
    text = str(census)
    for word in ACCOUNTS + ["Post-Box", "Benachrichtigungen", "Ungelesene", "x=s", "/app"]:
        assert word not in text


@pytest.mark.parametrize("second", ["same", "Benachrichtigungen"])
@pytest.mark.parametrize("variant", VARIANTS)
def test_a_switch_label_holding_a_section_word_as_a_token_drops_its_row(bank, variant, second):
    bank.sections = "before"
    bank.section_mark = "none"
    bank.section_labels = [variant, variant if second == "same" else second]
    every_account_read(bank)


@pytest.mark.parametrize("variant", VARIANTS)
def test_a_postbox_of_one_account_with_a_variant_switch_reads_only_that_account(bank, variant):
    bank.accounts = ["Alex Muster"]
    bank.sections = "before"
    bank.section_mark = "none"
    bank.section_labels = [variant, "Benachrichtigungen"]
    rows = listing(bank)
    assert [(r["title"], r["tab"], r["account_folder"]) for r in rows] ==         [("Kontoauszug 01/2031", "", "")]
    assert site.accounts_read() == [1]
    assert site.tabs_not_read() == []
    assert not section_followed(bank)
    assert all(method == "GET" for method, _url in bank.requests)
    assert bank.tab_page.evaluate("window.clicked") is False


def test_a_section_word_run_into_hidden_words_is_no_token_and_its_row_stops(bank):
    bank.accounts = ["Alex Muster"]
    bank.sections = "before"
    bank.section_mark = "none"
    bank.section_labels = ["Post-Box" + SQUEEZED % "aktuelle Seite", "Benachrichtigungen"]
    rows = listing(bank)
    assert [(r["tab"], r["account_folder"]) for r in rows] == [("", "")]
    assert site.tabs_not_read() == [
        "a row of account tabs also holds a link to a Postbox section"]
    assert not section_followed(bank)


def test_thirty_variant_switches_are_counted_within_the_census_limit(bank):
    bank.sections = "before"
    bank.section_mark = "none"
    bank.section_labels = list(OBERSTK)
    bank.section_boxes = 30
    bank.tab_page.goto(site.URLS["documents"])
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_bars"] == 1
    assert 0 < census["account_tab_section_bars"] <= site._CENSUS_LIMIT
    per_bar = census["account_tab_section_labels_per_bar"]
    assert all(type(n) is int and 0 <= n <= site._CENSUS_LIMIT for n in per_bar)
    assert {r["tab"] for r in listing(bank)} == {"", "Mia Muster"}


# -- the function panel OberstK pasted on 0.73.0 (#169) ---------------------------------
#
# An invented copy of the structure, every id and token made up. The section
# switch is two ing-button elements carrying an href, one to the Postbox
# and one to another page, and two delegate links to javascript. None is a
# link to the list's own page, so the panel is never a row of tabs, and
# 0.72.0's second row was something else.

PANEL = (
    '<function-panel class="u-b2gcontext--hidden" id="id4f2a9c71e" aria-label="Funktionsleiste">'
    '<span slot="primary">'
    '<ing-button role="link" outline="" font16="" indigo="" href="./postbox?x=Zq7Lp2Vb%d" '
    'id="id3c81d07aa" tabindex="0" type="submit">Post-Box</ing-button>'
    '<ing-button role="link" outline="" font16="" indigo="" '
    'href="./postbox_benachrichtigungen?x=Zq7Lp2Vb%d" id="id9b25e6f10" tabindex="0" '
    'type="submit">Benachrichtigungen</ing-button>'
    '</span>'
    '<span slot="secondary" role="listitem"><span class="function-panel__close">'
    '<button class="panel__close u-visible-sm" type="button" aria-label="Schliessen">x</button>'
    '</span><span class="function-panel__delegates">'
    '<a href="javascript:;"> Post-Box </a><a href="javascript:;"> Benachrichtigungen </a>'
    '</span></span></function-panel>')


def test_oberstks_function_panel_is_no_row_and_every_account_is_read(bank):
    bank.above = PANEL
    every_account_read(bank)
    assert not any("Zq7Lp2Vb" in url for _m, url in bank.requests)


def test_oberstks_function_panel_is_counted_as_buttons_and_script_links(bank):
    bank.above = PANEL
    bank.tab_page.goto(site.URLS["documents"])
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_bars"] == 1 and census["account_tab_section_bars"] == 0
    # Only the Post-Box button links to the list's own page.
    assert census["account_tab_button_links"] == 1
    assert census["account_tab_button_rows"] == 0
    assert census["account_tab_script_links"] == 2
    text = str(census)
    for word in ACCOUNTS + ["Post-Box", "Zq7Lp2Vb", "ing-button", "javascript"]:
        assert word not in text


def test_account_tabs_drawn_as_ing_buttons_are_said_and_counted(bank):
    bank.bar = "ing-buttons"
    rows = listing(bank)
    assert {r["tab"] for r in rows} == {""}
    assert site.no_account_tabs() == ["postbox"]
    assert bank.tab_page.evaluate("window.clicked") is False
    census = site.postbox_census(bank.tab_page)
    assert census["account_tab_bars"] == 0
    assert census["account_tab_button_links"] == 3
    assert census["account_tab_button_rows"] == 1


@pytest.mark.parametrize("reason", ["unmarked", "equivalent"])
def test_named_home_folder_refuses_unreadable_tabs_in_browser(bank, reason):
    if reason == "unmarked":
        bank.mark = "none"
        folder = ACCOUNTS[1]
        why = "which account tab is selected cannot be told"
    else:
        folder = "Märta"
        bank.accounts = [ACCOUNTS[0], folder, "Ma\u0308rta"]
        why = "two account tabs carry the same name"
    with pytest.raises(site.ListStopped, match=why):
        site._all_rows(bank.tab_page, {"read_archive": False, "home_account_folder": folder},
                       fresh=True)
    assert "rows" not in site._listing
    assert not any("x=t" in url or "x=d" in url for _method, url in bank.requests)


def test_named_home_folder_accepts_no_tab_bar_in_browser(bank):
    bank.accounts = [ACCOUNTS[0]]
    bank.bar = "none"
    rows = site._all_rows(bank.tab_page, {"read_archive": False, "home_account_folder": ACCOUNTS[0]},
                          fresh=True)
    assert [(r["title"], r["tab"]) for r in rows] == [("Kontoauszug 01/2031", "")]
    assert not any("x=t" in url or "x=d" in url for _method, url in bank.requests)
