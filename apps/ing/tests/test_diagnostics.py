"""Diagnostics say what the Postbox on screen shows without exposing the owner,
and without moving the tab."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ing_docs as docs
import ing_site as site
from paperpull_core import redact

POSTBOX = site.URLS["documents"]


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(redact, "_PRIVATE_WORDS", [])
    config = json.loads((Path(site.__file__).parent / "config.example.json").read_text())
    config.update(owner="May Price", output_dir=str(tmp_path / "output"),
                  profile_dir=str(tmp_path / "profile"))
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    args = docs.build_parser().parse_args(["--config", str(path)])
    return docs.App(args)


def test_diagnose_away_from_the_postbox_reports_no_listing_rather_than_zero(
        app, monkeypatch, capsys):
    page = SimpleNamespace(url="https://banking.ing.de/app/obligo")
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda page: None)
    monkeypatch.setattr(site, "survey", lambda page: {
        "pages": [{"title": "May Price"}], "responses": []})

    app.cmd_diagnose()

    text = (app.paths.diagnostics / "diagnose-documents.json").read_text()
    report = json.loads(text)
    assert report["collected"] is None
    assert "collect_error" in report
    assert "May" not in text and "Price" not in text
    assert "Rows collected: unavailable" in capsys.readouterr().out


def _row(subject, date="28.01.2026", unread=False, link="download"):
    return {"kind": "Kontoauszug", "subject": subject, "date": date, "unread": unread,
            "hrefs": ["%s?3-1.-rows-0-%s" % (POSTBOX, link)] if link else []}


class Postbox:
    """The Postbox on screen, which Diagnose reads as it stands."""
    url = POSTBOX

    def __init__(self, rows, empty=False):
        self.rows = rows
        self.empty = empty    # only ING's notice that nothing matches
        self.looks = []

    def locator(self, _selector):
        return SimpleNamespace(count=lambda: 0, inner_text=lambda timeout=None: "")

    def title(self):
        return "Internetbanking"

    def goto(self, *_a, **_kw):
        pytest.fail("Diagnose must not move the tab")

    def evaluate(self, _js, arg=None):
        assert isinstance(arg, dict) and "rowSelectors" in arg, "Diagnose only reads rows"
        self.looks.append(arg["scroll"])
        return {"table_present": True, "settled": True, "truncated": False, "empty": self.empty,
                "pagination": 0, "rows": self.rows}


def test_diagnose_reads_the_postbox_on_screen_and_says_what_it_left_out(
        app, monkeypatch, capsys):
    page = Postbox([_row("Kontoauszug 1/2026"),
                    _row("Kontoauszug 2/2026", "28.02.2026", unread=True),
                    _row("Kontoauszug 3/2026", "Heute"),
                    _row("Kontoauszug 4/2026", "28.04.2026", link=""),
                    _row("Kontoauszug 5/2026", "28.05.2026", link="archivieren")])
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(site, "survey", lambda page: {"pages": [], "responses": []})
    monkeypatch.setitem(app.config, "include_unread", False)

    app.cmd_diagnose()

    out = " ".join(capsys.readouterr().out.split())
    assert page.looks == [False]
    assert "Rows collected: 1 " in out
    assert ("Left out: 1 without a readable date, 1 marked unread, 1 without a download "
            "link, 0 with several, 1 with one this app does not follow.") in out
    text = (app.paths.diagnostics / "diagnose-documents.json").read_text()
    report = json.loads(text)
    assert report["collected"] == 1 and "collect_error" not in report
    for said in (out, text):
        assert "/2026" not in said and "-rows-" not in said and "Kontoauszug" not in said


def test_diagnose_says_when_the_list_on_screen_shows_only_the_notice(app, monkeypatch, capsys):
    page = Postbox([], empty=True)
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(site, "survey", lambda page: {"pages": [], "responses": []})

    app.cmd_diagnose()

    out = " ".join(capsys.readouterr().out.split())
    assert page.looks == [False]
    assert "Rows collected: 0 " in out
    assert ("The list on screen shows only ING's notice that nothing matches. A run opens "
            "the list by its own address first, which clears any search or filter, and "
            "reads the notice as an empty list only then.") in out
    report = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text())
    assert report["only_the_notice"] is True and "collect_error" not in report


def test_diagnose_failure_is_reported_and_not_a_success(app, monkeypatch, capsys):
    # A tab at ING's own address, the only one Diagnose reads (#453).
    tab = SimpleNamespace(url=site.BASE + "/app/postbox")
    monkeypatch.setattr(app, "page", lambda: tab)
    monkeypatch.setattr(site, "looks_signed_out", lambda page: False)
    monkeypatch.setattr(site, "detect_security_challenge", lambda page: None)

    def broken(page):
        raise RuntimeError("survey unavailable")

    monkeypatch.setattr(site, "survey", broken)
    with pytest.raises(SystemExit) as stopped:
        app.cmd_diagnose()
    assert stopped.value.code == 1
    assert "survey failed" in capsys.readouterr().out.lower()
    report = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text())
    assert "error" in report


def test_diagnose_refuses_the_sign_in_page_without_surveying_it(app, monkeypatch, capsys):
    page = SimpleNamespace(url="https://apps.ing.de/dare/",
                           locator=lambda *_: pytest.fail("the sign-in page must not be read"))
    monkeypatch.setattr(app, "page", lambda: page)
    monkeypatch.setattr(site, "survey", lambda *_: pytest.fail("sign-in must not be surveyed"))

    # ING signs in on a host of its own, which this app does not read. So
    # Diagnose asks nothing of that tab, and its file says the tab was not
    # read and why (#453). The survey written after it ends the report as
    # one that read nothing.
    app.cmd_diagnose()
    report = json.loads((app.paths.diagnostics / "diagnose-documents.json").read_text())
    assert report["tab_not_read"] is True and "survey" not in report
    assert report["why"] == "the tab was not at an address this app reads"
    assert "did not read the open tab" in " ".join(capsys.readouterr().out.split())


def test_the_owner_is_private_before_any_diagnostic_is_written(app):
    assert redact.redact("May Price") == "[name] [name]"


def test_open_browser_uses_the_official_ing_login_entry(app, monkeypatch):
    opened = {}

    def open_browser(profile, port, url, **kwargs):
        opened.update(profile=profile, port=port, url=url, **kwargs)
        return "browser"

    monkeypatch.setattr(docs.browser_launcher, "open_signin_browser", open_browser)
    app.cmd_open_browser()

    assert opened["url"] == "https://banking.ing.de/app/obligo"
    assert opened["port"] == "9308"
    assert opened["prefer_real"] is True


def test_record_opts_in_to_html_navigation_metadata(app, monkeypatch):
    from paperpull_core import recorder

    called = {}
    monkeypatch.setattr(app, "page", lambda: object())

    def record(*args, **kwargs):
        called.update(kwargs)
        return "recording.json"

    monkeypatch.setattr(recorder, "record_session", record)
    app.cmd_record()
    assert called["include_html"] is True


def test_record_and_diagnose_choose_a_banking_tab_over_a_login_tab(monkeypatch):
    class Page:
        def __init__(self, url):
            self.url = url

        def is_closed(self):
            return False

        def locator(self, selector):
            return SimpleNamespace(count=lambda: 0)

    login = Page("https://apps.ing.de/dare/")
    old_banking = Page("https://banking.ing.de/app/old")
    current_banking = Page("https://banking.ing.de/app/current")
    app = object.__new__(docs.App)
    app._work_page = None
    app._cdp_mode = True
    app._requests = object()
    app.config = {}
    monkeypatch.setattr(app, "browser", lambda: SimpleNamespace(
        pages=[login, old_banking, current_banking]))

    assert app.page() is current_banking


def test_survey_reports_the_page_without_clicking_its_postbox_link(monkeypatch):
    class Page:
        url = "https://banking.ing.de/app/overview"

        def on(self, *args):
            pass

        def wait_for_timeout(self, ms):
            pass

        def remove_listener(self, *args):
            pass

        def get_by_role(self, *args, **kwargs):
            pytest.fail("diagnostics must not click a bank control")

    summary = {"controls": [{"role": "link", "text": "Postbox", "survey": True}]}
    monkeypatch.setattr(site, "_page_summary", lambda page: summary)
    report = site.survey(Page(), dwell_ms=0)
    assert report["pages"] == [summary]
    assert report["postbox_structure"] == {"inspected": False}


def test_postbox_census_rejects_another_host_without_inspecting_it():
    page = SimpleNamespace(url="https://banking.ing.de.attacker.invalid/app/postbox/postbox")
    with pytest.raises(site.SessionExpired):
        site.postbox_census(page)


def test_postbox_census_rejects_invalid_counts():
    result = dict(table_present=True, filter_present=True, truncated=False,
                  rows=1, rows_with_kind=1, rows_with_subject=1, rows_with_date=1,
                  rows_with_parseable_date=1, rows_with_download=2,
                  statement_candidates=0, tax_candidates=0, unread_rows=0,
                  pagination_controls=0)
    page = SimpleNamespace(url="https://banking.ing.de/app/postbox/postbox",
                           evaluate=lambda *_: result)
    with pytest.raises(RuntimeError, match="inconsistent"):
        site.postbox_census(page)


def test_postbox_census_rejects_mutually_inconsistent_categories():
    result = dict(table_present=True, filter_present=True, truncated=False,
                  rows=1, rows_with_kind=1, rows_with_subject=1, rows_with_date=1,
                  rows_with_parseable_date=1, rows_with_download=1,
                  statement_candidates=1, tax_candidates=1, unread_rows=0,
                  pagination_controls=0)
    page = SimpleNamespace(url="https://banking.ing.de/app/postbox/postbox",
                           evaluate=lambda *_: result)
    with pytest.raises(RuntimeError, match="inconsistent"):
        site.postbox_census(page)


def test_postbox_census_rejects_dates_without_a_date_field():
    result = dict(table_present=True, filter_present=True, truncated=False,
                  rows=1, rows_with_kind=1, rows_with_subject=1, rows_with_date=0,
                  rows_with_parseable_date=1, rows_with_download=1,
                  statement_candidates=0, tax_candidates=0, unread_rows=0,
                  pagination_controls=0)
    page = SimpleNamespace(url="https://banking.ing.de/app/postbox/postbox",
                           evaluate=lambda *_: result)
    with pytest.raises(RuntimeError, match="inconsistent"):
        site.postbox_census(page)


def test_postbox_census_does_not_export_unexpected_page_values():
    result = dict(table_present=True, filter_present=False, truncated=False,
                  rows=1, rows_with_kind=1, rows_with_subject=1, rows_with_date=1,
                  rows_with_parseable_date=1, rows_with_download=1,
                  statement_candidates=0, tax_candidates=0, unread_rows=1,
                  pagination_controls=0,
                  customer="May Price", href="private-account-id")
    page = SimpleNamespace(url="https://banking.ing.de/app/postbox/postbox_archiv",
                           evaluate=lambda *_: result)
    census = site.postbox_census(page)
    assert census["area"] == "archive"
    assert "customer" not in census and "href" not in census
    assert "May Price" not in str(census) and "private-account-id" not in str(census)


# -- the account tabs answer, read only in the shape this app reads (#169) -------------

def _tab(label, marked=False):
    return {"label": label, "href": POSTBOX + "?x=t1", "marked": marked, "classes": ["pill"]}


def _bar(*labels, count=None):
    tabs = [_tab(label, n == 0) for n, label in enumerate(labels)]
    return {"count": len(tabs) if count is None else count, "tabs": tabs}


class TabsPage:
    url = POSTBOX

    def __init__(self, answer):
        self.answer = answer

    def evaluate(self, js, arg=None):
        assert js == site._TABS_JS
        return self.answer


def _good():
    return {"list": True, "loose": 0, "found": 2,
            "bars": [_bar("Post-Box", "Benachrichtigungen"), _bar("Ana Beispiel", "Ben Beispiel")]}


def test_a_well_shaped_answer_is_read_with_its_section_dropped():
    bar, why = site._tabs_or_why(TabsPage(_good()))
    assert why == "" and bar["labels"] == ["Ana Beispiel", "Ben Beispiel"]
    census = site._tab_census(TabsPage(_good()))
    assert census["account_tabs_read"] is True and census["account_tab_section_bars"] == 1


def _broken(change):
    answer = _good()
    change(answer)
    return answer


@pytest.mark.parametrize("change", [
    lambda a: a.update(found="2"),
    lambda a: a.update(found=-1),
    lambda a: a.update(found=True),
    lambda a: a.update(loose="0"),
    lambda a: a.update(loose=-3),
    lambda a: a.update(found=1),                       # fewer than it answered
    lambda a: a.update(bars=["Post-Box", "Benachrichtigungen"]),
    lambda a: a["bars"][1].update(count="2"),
    lambda a: a["bars"][1].update(count=True),
    lambda a: a["bars"][1].update(count=-2),
    lambda a: a["bars"][1].update(count=5),            # more tabs than it answered
    lambda a: a["bars"][0].update(tabs=["Post-Box", "Benachrichtigungen"]),
    lambda a: a["bars"][1]["tabs"][0].update(marked="true"),
])
def test_a_tabs_answer_of_another_shape_is_never_partly_trusted(change):
    assert site._tabs_or_why(TabsPage(_broken(change))) == (None, site._STRANGE)
    assert site._tab_census(TabsPage(_broken(change))) == {"account_tabs_read": False}


def test_the_count_of_section_labels_per_row_is_numbers_only_and_kept_whole():
    from paperpull_core import failure
    from paperpull_core.words import shape_tree, words_for
    answer = {"list": True, "loose": 0, "found": 3,
              "bars": [_bar("2 Post-Box", "Ungelesene Benachrichtigungen"),
                       _bar("Ana Beispiel", "Ben Beispiel"),
                       _bar("Einstellungen", "Hilfe")]}
    census = site._tab_census(TabsPage(answer))
    assert census["account_tab_section_labels_per_bar"] == [2, 0, 0]
    assert all(type(n) is int and 0 <= n <= site._CENSUS_LIMIT
               for n in census["account_tab_section_labels_per_bar"])
    site._tabs_or_why(TabsPage(answer))
    facts = site.tab_stop_facts("the Postbox shows more than one row of account tabs")
    assert facts["section_labels_per_row"] == [2, 0, 0]
    assert failure._only_safe(facts) == facts
    assert shape_tree(facts, words_for("ING"), full_list=True) == facts


# -- the support report carries the tab facts (#169) -----------------------------------
#
# The panel's support report is the survey Diagnose writes, which is the
# file a person with no account tabs found is told to attach. So it carries
# the same numbers the failure file does, and no word of the page.

class SurveyedPage:
    """The Postbox on screen as the survey sees it. Only the tab script is
    answered, every other script fails, as a page may."""
    url = POSTBOX

    def __init__(self, answer):
        self.answer = answer

    def evaluate(self, js, arg=None):
        if js == site._TABS_JS:
            return self.answer
        raise RuntimeError("not answered here")

    def __getattr__(self, name):
        raise AttributeError(name)


def test_the_support_report_carries_the_tab_facts_by_number_only(app):
    answer = {"list": True, "loose": 0, "found": 0, "bars": [],
              "buttons": 3, "buttonRows": 1, "scripts": 2}
    app._work_page = SurveyedPage(answer)
    app.write_survey()
    found = sorted(app.paths.diagnostics.glob("survey-*.json"))
    assert found
    text = found[-1].read_text(encoding="utf-8")
    tabs = json.loads(text)["extra"]["tabs"]
    assert tabs["button_links"] == 3 and tabs["button_rows"] == 1
    assert tabs["script_links"] == 2 and tabs["rows"] == 0
    assert tabs["read_on"] == "postbox"
    for leak in ("x=", "pill", "May", "Price"):
        assert leak not in text


def test_the_support_report_names_no_tab_beside_two_rows(app):
    answer = {"list": True, "loose": 0, "found": 2, "buttons": 0, "buttonRows": 0, "scripts": 0,
              "bars": [_bar("Ana Beispiel", "Ben Beispiel", "Cleo Beispiel"),
                       _bar("Ben Beispiel", "Cleo Beispiel")]}
    app._work_page = SurveyedPage(answer)
    app.write_survey()
    text = sorted(app.paths.diagnostics.glob("survey-*.json"))[-1].read_text(encoding="utf-8")
    tabs = json.loads(text)["extra"]["tabs"]
    assert tabs["links_in_each_row"] == [3, 2]
    assert tabs["same_labels_in_each_row"] == [2, 2]
    for leak in ("Ana", "Ben", "Cleo", "Beispiel", "x=t1", "pill"):
        assert leak not in text


# -- the account row among several rows (#169) -----------------------------------------

@pytest.mark.parametrize("label", [
    "Alle", "Ungelesen", "Gelesen (12)", "Ungelesene 3", "All", "Unread", "2025", "99+",
    "Neueste", "Zeitraum", "Aktuelles Jahr", "Letzte 30 Tage", "Letzte 90 Tage",
    "Letzte 12 Monate", "Seit 2024", "Last 30 days", "2024 - 2025", "Januar 2025",
    "Februar 2025", "März 2025", "Dez 2024", "May 2025", "Alle anzeigen", "Nur ungelesene",
    "Aufsteigend", "Neueste zuerst", "Show all", ""])
def test_a_label_of_only_filter_words_names_no_account(label):
    assert site._is_filter_label(label)


@pytest.mark.parametrize("label", [
    "Ana Beispiel", "Gemeinschaftskonto", "Extra-Konto 1234", "Alle Muster", "Depot",
    "August", "Mai", "Jan", "April"])
def test_a_label_with_a_name_is_no_filter(label):
    assert not site._is_filter_label(label)


def _plain(*labels, selected=None):
    return {"count": len(labels), "tabs": [
        {"label": label, "href": POSTBOX + "?x=p%d" % n, "marked": n == selected,
         "classes": ["pill"]} for n, label in enumerate(labels)]}


def test_a_filter_row_marked_beside_an_account_row_marking_none_is_never_the_account_row():
    """A row filtering the list marks its current link the way a switcher
    does, beside an account row that marks none (review of #169)."""
    answer = {"list": True, "loose": 0, "found": 2, "buttons": 0, "buttonRows": 0,
              "scripts": 0, "bars": [
        _plain("Ana Beispiel", "Ben Beispiel", "Cem Beispiel"),
        _plain("Alle", "Ungelesen", "Gelesen", selected=0)]}
    # The same rows with names in the filter's place are read, so the
    # refusal below is the filter words' alone.
    named = {**answer, "bars": [answer["bars"][0],
                                _plain("Dora Beispiel", "Emil Beispiel", "Finn Beispiel",
                                       selected=0)]}
    site.set_marked_row_opt_in(True)
    assert site._tabs_or_why(TabsPage(named))[1] == ""
    site.remember_home("")
    site.set_marked_row_opt_in(True)
    bar, why = site._tabs_or_why(TabsPage(answer))
    assert bar is None and why == "the Postbox shows more than one row of account tabs"
    assert site.rows_passed_over() == 0


def test_the_census_describes_the_row_a_run_reads_among_several():
    site.remember_home("")
    site.set_marked_row_opt_in(True)
    answer = {"list": True, "loose": 0, "found": 2, "buttons": 0, "buttonRows": 0,
              "scripts": 2, "bars": [
        _plain("Ana Beispiel", "Ben Beispiel"),
        _plain("Ana Beispiel", "Ben Beispiel", "Cem Beispiel", selected=1)]}
    census = site._tab_census(TabsPage(answer))
    assert census["account_tabs"] == 3 and census["account_tab_selected_told"] is True
    assert site.rows_passed_over() == 0
    bar, why = site._tabs_or_why(TabsPage(answer))
    assert why == "" and bar["selected"] == 1
    assert site.rows_passed_over() == 1
    site.remember_home("")
    assert site.rows_passed_over() == 0


@pytest.mark.parametrize("button_rows", [1, None])
def test_a_row_of_buttons_beside_two_rows_leaves_none_chosen(button_rows):
    """A row drawn as ing-buttons is counted apart and never read, so a
    page showing one, or whose buttons were not counted, is not chosen
    from (review of #169)."""
    answer = {"list": True, "loose": 0, "found": 2, "buttons": 2,
              "buttonRows": button_rows, "scripts": 0, "bars": [
                  _plain("Ana Beispiel", "Ben Beispiel"),
                  _plain("Ana Beispiel", "Ben Beispiel", "Cem Beispiel", selected=1)]}
    if button_rows is None:
        answer["buttons"] = None
    bar, why = site._tabs_or_why(TabsPage(answer))
    assert bar is None and why == "the Postbox shows more than one row of account tabs"


@pytest.mark.parametrize("label,filter_label", [
    ("2024-2025", True), ("2024/25", True), ("24/25", True), ("2024\u20132025", True),
    ("2024", True), ("Alle 2024-2025", True), ("Ana Beispiel", False),
    ("Ana 2024-2025", False)])
def test_a_year_or_a_year_range_is_a_filter_token(label, filter_label):
    assert site._is_filter_label(label) is filter_label


def test_a_row_of_year_ranges_is_never_the_account_row():
    answer = {"list": True, "loose": 0, "found": 2, "buttons": 0, "buttonRows": 0,
              "scripts": 0, "bars": [
        _plain("Ana Beispiel", "Ben Beispiel", "Cem Beispiel"),
        _plain("2023-2024", "2024/25", "24/25", selected=0)]}
    site.remember_home("")
    site.set_marked_row_opt_in(True)
    bar, why = site._tabs_or_why(TabsPage(answer))
    assert bar is None and why == "the Postbox shows more than one row of account tabs"


def test_the_census_reads_no_row_that_discover_would_then_refuse():
    """A row marked alone but holding two alike names is refused by
    Discover, so the census reads none (review of #169)."""
    site.remember_home("")
    site.set_marked_row_opt_in(True)
    answer = {"list": True, "loose": 0, "found": 2, "buttons": 0, "buttonRows": 0,
              "scripts": 0, "bars": [
                  _plain("Ana Beispiel", "Ben Beispiel"),
                  _plain("Ana Beispiel", "Ana Beispiel", "Cem Beispiel", selected=1)]}
    try:
        census = site._tab_census(TabsPage(answer))
        assert census["account_tabs"] == 0 and census["account_tab_selected_told"] is None
        assert site._tabs_or_why(TabsPage(answer)) == (None, "two account tabs carry the same name")
    finally:
        site.remember_home("")


def test_a_second_row_with_two_links_marked_leaves_none_chosen():
    """A row whose selection cannot be told, two links marked, may hold
    accounts, so it is never passed over (review of #169)."""
    site.remember_home("")
    site.set_marked_row_opt_in(True)
    two = _plain("Dora Beispiel", "Emil Beispiel", "Finn Beispiel", selected=0)
    two["tabs"][1]["marked"] = True
    answer = {"list": True, "loose": 0, "found": 2, "buttons": 0, "buttonRows": 0,
              "scripts": 0, "bars": [
                  _plain("Ana Beispiel", "Ben Beispiel", "Cem Beispiel", selected=1), two]}
    try:
        bar, why = site._tabs_or_why(TabsPage(answer))
        assert bar is None and why == "the Postbox shows more than one row of account tabs"
    finally:
        site.remember_home("")
