"""ING's account tabs (#169), each account's Postbox and archive read alone.

MelleD's Postbox shows one tab per account above the list, their own and
each child's, in the archive too, in the same order every sign-in. The plain
list address opens the first account. A tab is a link to the list's own page
with an opaque value that changes on every page, and following it is a GET.
How the selected tab is marked was not recorded, so the stand-in marks it
the ways the app reads (a class word, aria, or classes the others lack).

The runs go through the app's main against the stand-in tab of
test_a_run_against_the_postfach.py, given tabs. Every name, subject and date
here is invented.
"""
import csv
import json
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import storage  # noqa: F401  binds this provider's AppSpec
import ing_docs as docs
import ing_site as site
from paperpull_core import renaming
from paperpull_core import storage as core_storage
from paperpull_core.run_reporting import MARK_ENV, PREFIX, ListNotRead

from test_a_run_against_the_postfach import (ARCHIVE, LISTS, POSTBOX, Bank, Home, statement,
                                              tax, whose, pdf_of)

OWN, MIA, LEO = "Alex Muster", "Mia Muster", "Leo Muster"
TAB_HREF = re.compile(r"x=tab(\d+)-(\d+)$")


class FakeRoute:
    """A request of the page a route handler is asked about."""

    def __init__(self, url, frame="main"):
        self.request = self
        self.url = url
        self.frame = frame
        self.aborted = self.continued = False

    def is_navigation_request(self):
        return True

    def abort(self):
        self.aborted = True

    def fallback(self):
        self.continued = True


class TabbedBank(Bank):
    """The banking tab with account tabs. `accounts` are the tab labels in
    the order shown, the first the one the plain address opens, and
    `by_account` what each account's two lists show. Each page's tab links
    carry its version, so only the page on screen answers one.

    `lands` sends a followed tab to another account, `mark` says how the
    selected tab is marked ("class", "aria-selected", "aria-current",
    "superset", "none", "two"), `order_after_follow` shows the tabs in
    another order on a followed tab's page, and `bars` and `loose` stand
    for a page with two tab bars or a box of links not read as one."""

    def __init__(self, accounts=(OWN, MIA, LEO)):
        super().__init__()
        self.accounts = list(accounts)
        self.by_account = {a: {"postbox": [], "archive": []} for a in self.accounts}
        self.current = self.accounts[0]
        self.lists = self.by_account[self.current]
        self.lands = {}
        self.mark = "class"
        self.order_after_follow = None
        self.labels_shown = None
        self.bars = 1
        self.extra_rows = []       # (links, marked) of other rows beside the account tabs
        self.extra_first = False
        self.loose = 0
        self.redirect_off = ""     # another host a followed tab's page moves on to
        self.frame_off = ""        # another host a frame inside a followed tab loads
        self.frame_requests = []
        self.off_host_requests = []
        self.button_rows = 0       # rows of ing-buttons counted beside (None: not counted)
        self.hrefs = {}            # label -> an href to show in place of the tab's own
        self.tab_gotos = []
        # ING's section switch, rows of same-path links whose labels are its
        # sections (OberstK, #169), drawn "before" or "after" the account
        # tabs, on a followed tab's page too unless `sections_on_followed`
        # is off. `tabs_on_followed` off shows a followed page without the
        # account tabs. `answer` stands in for the whole answer.
        self.sections = []
        self.section_place = "before"
        self.sections_on_followed = True
        self.tabs_on_followed = True
        self.answer = None

    def goto(self, url, **kw):
        if self.list_session is not None:
            return super().goto(url, **kw)
        m = TAB_HREF.search(urlsplit(url).query) if urlsplit(url).query else None
        area = site._list_area(url)
        if m and area:
            self.tab_gotos.append(url)
            version, i = int(m.group(1)), int(m.group(2))
            self.gotos.append(url)
            self.version += 1
            self.url = LISTS[area]
            if version != self.version - 1:
                # A tab link read from an earlier page opens nothing new.
                self.acted.append("followed a tab link of an earlier page")
                return
            # The tab's own address goes through the route the app holds,
            # which must let it on.
            own = FakeRoute(url)
            if self.routed:
                self.routed(own)
                if not own.continued:
                    raise RuntimeError("net::ERR_FAILED")
            if self.frame_off:
                # A frame of another host inside the tab's page (a consent
                # box, say) loads as the page's own.
                frame = FakeRoute(self.frame_off, frame="consent")
                if self.routed:
                    self.routed(frame)
                if not frame.aborted:
                    self.frame_requests.append(self.frame_off)
            if self.redirect_off:
                # The tab's page moves on to another host by a script, a new
                # navigation the page starts, so the route sees it. Only a
                # request the app lets through reaches it. (A server redirect
                # is never routed, which Playwright documents.)
                hop = FakeRoute(self.redirect_off)
                if self.routed:
                    self.routed(hop)
                if hop.aborted:
                    raise RuntimeError("net::ERR_FAILED")
                self.off_host_requests.append(self.redirect_off)
                self.url = self.redirect_off
                return
            label = self.accounts[i]
            self.current = self.lands.get(label, label)
            self.url = LISTS[area] + "?x=shown%d" % self.version
            self.lists = self.by_account[self.current]
            return
        super().goto(url, **kw)
        if url in LISTS.values():
            self.current = self.accounts[0]
            self.lists = self.by_account[self.current]

    def evaluate(self, js, arg=None):
        if isinstance(arg, dict) and "mark" in arg and js == site._TABS_JS:
            return self._tabs()
        return super().evaluate(js, arg)

    def _tabs(self):
        """What _TABS_JS answers, every box of same-path links above the
        list, the section switch among them."""
        if self.answer is not None:
            return self.answer
        area = site._list_area(self.url)
        if area is None or self.password:
            return {"list": False, "loose": 0, "found": 0, "bars": []}
        followed = "shown" in urlsplit(self.url).query
        bars = []
        if len(self.accounts) >= 2 and (self.tabs_on_followed or not followed):
            labels = list(self.accounts)
            if followed and self.order_after_follow:
                labels = list(self.order_after_follow)
            if self.labels_shown:
                labels = list(self.labels_shown)
            tabs = []
            for label in labels:
                name = site.tab_label(label)
                i = self.accounts.index(name) if name in self.accounts else 0
                selected = name == self.current
                href = self.hrefs.get(label, "%s?x=tab%d-%d" % (LISTS[area], self.version, i))
                marked = (self.mark in ("class", "aria-selected", "aria-current") and selected)                     or self.mark == "two" and labels.index(label) < 2
                classes = ["pill"] + (["pill-on"] if self.mark == "superset" and selected else [])
                tabs.append({"label": label, "href": href, "marked": marked, "classes": classes})
            bars = [{"count": len(tabs), "tabs": tabs[:site._MAX_TABS + 1]}
                    for _ in range(self.bars)]
            side = [{"count": n, "tabs": [
                {"label": "Zusatz %d-%d" % (r, k), "href": "%s?x=side%d-%d" % (LISTS[area], r, k),
                 "marked": k < marked, "classes": ["side"]} for k in range(n)]}
                for r, (n, marked) in enumerate(self.extra_rows)]
            bars = side + bars if self.extra_first else bars + side
        if self.sections and (self.sections_on_followed or not followed):
            switch = [{"count": len(words), "tabs": [
                {"label": w, "href": "%s?x=sec%d-%d" % (LISTS[area], self.version, n),
                 "marked": n == 0, "classes": ["btn"] + (["btn--active"] if n == 0 else [])}
                for n, w in enumerate(words)]} for words in self.sections]
            bars = switch + bars if self.section_place == "before" else bars + switch
        # The other links counted beside, as the page script answers them.
        return {"list": True, "loose": self.loose, "found": len(bars), "bars": bars,
                "buttons": 0, "buttonRows": self.button_rows, "scripts": 0}


class TabHome(Home):
    def __init__(self, tmp_path, monkeypatch, capsys):
        super().__init__(tmp_path, monkeypatch, capsys)
        self.bank = TabbedBank()
        monkeypatch.setattr(docs.App, "page", lambda app: self.bank)
        monkeypatch.setattr(docs.App, "_on_its_site", lambda app: self.bank)

    def run(self, *flags):
        self.capsys.readouterr()
        for kept in (self.bank.gotos, self.bank.looked, self.bank.fetched, self.bank.stale,
                     self.bank.tab_gotos):
            kept.clear()
        site._listing.clear()
        self.stopped = None
        try:
            code = docs.main(["--config", str(self.cfg), *flags])
        except SystemExit as stop:
            self.stopped, code = stop, stop.code
        said = self.said = " ".join(self.capsys.readouterr().out.split())
        assert self.bank.acted == []
        # Only the two lists, by their own addresses, and tab links of the
        # page on screen are ever opened.
        assert set(self.bank.gotos) - set(self.bank.tab_gotos) <= {POSTBOX, ARCHIVE}
        return code, said

    def files(self) -> dict:
        """Whose bytes each PDF holds, by its path under the output folder."""
        return {p.relative_to(self.out).as_posix(): whose(p.read_bytes())
                for p in sorted(self.out.rglob("*.pdf"))}

    def everything_said(self) -> str:
        """Every file a run writes that is not a record or a document."""
        texts = []
        for p in self.out.rglob("*"):
            if p.is_file() and p.suffix in (".log", ".txt", ".json") and p.name not in (
                    "progress.json", "discovery.json") and "Backups" not in p.parts:
                texts.append(p.read_text(encoding="utf-8", errors="replace"))
        return "\n".join(texts)


@pytest.fixture
def home(tmp_path, monkeypatch, capsys):
    site.remember_home("")
    yield TabHome(tmp_path, monkeypatch, capsys)
    site.remember_home("")


def home_only(home, said, why):
    """The listing read the account the Postbox opens on alone, said why,
    followed no tab and left a failure file for mapping the page."""
    known = home.store("discovery.json")
    assert known and all(not k.startswith("@") for k in known)
    assert home.bank.tab_gotos == []
    assert "Only the account the Postbox opens on was read, since %s" % why in said
    assert list((home.out / "Diagnostics").glob("failure-*.json"))
    assert names_said(said) == []


def three_accounts(home):
    b = home.bank
    b.by_account[OWN]["postbox"] = [statement("O1", 1), tax("O2")]
    b.by_account[OWN]["archive"] = [statement("O3", 1, 2019)]
    b.by_account[MIA]["postbox"] = [statement("M1", 1)]
    b.by_account[MIA]["archive"] = [statement("M2", 2, 2019)]
    b.by_account[LEO]["postbox"] = [statement("L1", 1), statement("L2", 2)]


@pytest.mark.parametrize("ambiguous", [False, True])
def test_default_range_downloads_when_the_holder_leaves_the_filter_alone(home, monkeypatch, ambiguous):
    three_accounts(home)
    if ambiguous:
        home.bank.bars = 2
    home.bank.apply_filter = False
    observe = home.bank.expect_response

    @contextmanager
    def observe_with_other_traffic(predicate, timeout):
        from supervised_page import Request

        with observe(predicate, timeout) as pending:
            yield pending
            request = Request(home.bank.url, home.bank.main_frame)
            request.post_data = "poll=1"
            home.bank.listeners["request"](request)

    monkeypatch.setattr(home.bank, "expect_response", observe_with_other_traffic)
    code, said = home.run_all()
    assert code == 0, said
    assert sorted(home.files().values()) == (
        ["O1", "O2", "O3"] if ambiguous else ["L1", "L2", "M1", "M2", "O1", "O2", "O3"])
    assert ("Only the account the Postbox opens on was read" in said) == ambiguous


def test_a_filtered_postbox_can_be_downloaded_with_the_default_archive(home, monkeypatch):
    three_accounts(home)
    observe = home.bank.expect_response

    def filter_postbox_only(predicate, timeout):
        home.bank.apply_filter = site._list_area(home.bank.url) == "postbox"
        return observe(predicate, timeout)

    monkeypatch.setattr(home.bank, "expect_response", filter_postbox_only)
    code, said = home.run_all()
    assert code == 0, said
    assert sorted(home.files().values()) == ["L1", "L2", "M1", "M2", "O1", "O2", "O3"]
    assert {area for area, _ in home.bank.manual_filters} == {"postbox"}


def test_a_new_child_tab_cannot_claim_the_home_folder_during_filter_confirmation(home, monkeypatch):
    home.configure(home_account_folder="Family", read_archive=False)
    home.bank.by_account[OWN]["postbox"] = [statement("O1")]
    activate = site.activate_guarded_download_area

    def add_child(page, *args):
        page.accounts.append("Family")
        return activate(page, *args)

    monkeypatch.setattr(site, "activate_guarded_download_area", add_child)
    _code, said = home.run_all()

    assert isinstance(home.stopped, ListNotRead), said
    assert home.bank.fetched == []
    assert home.files() == {}
    assert not home.listed_whole()


def test_home_only_fallback_leaves_resume_with_an_incomplete_listing(home):
    three_accounts(home)
    home.bank.bars = 2

    code, said = home.run_all()
    assert code == 0 and isinstance(home.stopped, ListNotRead), said
    assert sorted(home.files().values()) == ["O1", "O2", "O3"]
    assert "Discovery partial." in said
    assert not home.listed_whole()

    _code, said = home.run("--resume")
    assert isinstance(home.stopped, ListNotRead), said
    assert home.bank.fetched == []


@pytest.mark.parametrize("flags", [("--all", "--yes"), ("--pilot",)], ids=["all", "pilot"])
def test_a_failed_home_download_keeps_its_status_with_a_partial_list(home, monkeypatch, flags):
    home.configure(read_archive=False)
    home.bank.bars = 2
    home.bank.by_account[OWN]["postbox"] = [statement("O1")]
    home.bank.answer_with["O1"] = "failed"
    mark = "a" * 32
    monkeypatch.setenv(MARK_ENV, mark)

    code, said = home.run(*flags)

    assert home.bank.fetched
    assert home.files() == {}
    assert home.failed()
    result = json.loads(said.split(PREFIX + mark + " ", 1)[1])
    assert result["failed"] == result["stopped"] == result["list_not_read"] == 1
    assert not home.listed_whole()
    assert code == 1


def test_a_failed_home_download_on_resume_keeps_its_status_with_a_partial_list(home, monkeypatch):
    home.configure(read_archive=False)
    home.bank.bars = 2
    home.bank.by_account[OWN]["postbox"] = [statement("O1")]
    home.bank.answer_with["O1"] = "failed"
    code, said = home.run("--pilot")
    assert code == 1, said
    mark = "b" * 32
    monkeypatch.setenv(MARK_ENV, mark)
    home.bank.fetched.clear()

    code, said = home.run("--resume")

    assert home.bank.fetched
    assert home.files() == {}
    result = json.loads(said.split(PREFIX + mark + " ", 1)[1])
    assert result["failed"] == result["stopped"] == result["list_not_read"] == 1
    assert not home.listed_whole()
    assert code == 1


def test_an_empty_home_only_fallback_reports_an_unread_list(home, monkeypatch):
    home.configure(read_archive=False)
    home.bank.bars = 2
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.by_account[MIA]["postbox"] = [statement("M1", 2)]
    mark = "a" * 32
    monkeypatch.setenv(MARK_ENV, mark)

    code, said = home.run_all("--start-date", "2026-02-01", "--end-date", "2026-02-28")

    assert code == 0, said
    assert "Discovery partial." in said
    assert not home.listed_whole()
    result = json.loads(said.split(PREFIX + mark + " ", 1)[1])
    assert result["new_files"] == 0
    assert result["stopped"] == result.get("list_not_read") == 1, result


def names_said(text: str) -> list:
    low = text.lower()
    return [n for n in (OWN, MIA, LEO, "Muster", "Mia", "Leo") if n.lower() in low]


# -- each account read alone and filed apart --------------------------------------

def test_every_account_tab_is_read_and_each_is_filed_in_its_own_folder(home):
    three_accounts(home)
    code, said = home.run_all()
    assert code == 0 and home.stopped is None, said
    files = home.files()
    # The home account files as it always did, in the folder of its kind.
    assert files["Kontoauszuege/" + next(p.split("/")[-1] for p, w in files.items()
                                         if w == "O1")] == "O1"
    assert {w for p, w in files.items() if p.startswith("Kontoauszuege/Mia Muster/")} == \
        {"M1", "M2"}
    assert {w for p, w in files.items() if p.startswith("Kontoauszuege/Leo Muster/")} == \
        {"L1", "L2"}
    assert sorted(files.values()) == ["L1", "L2", "M1", "M2", "O1", "O2", "O3"]
    home_keys = [k for k, w in home.held().items() if w in ("O1", "O2", "O3")]
    assert home_keys and all(not k.startswith("@") for k in home_keys)
    assert {w for k, w in home.held().items() if k.startswith("@Mia Muster:")} == {"M1", "M2"}
    assert "ING shows 3 accounts as tabs" in said
    assert "Account 1 (the one the Postbox opens on): 3 document(s) listed" in said
    assert "Account 2 (tab 2): 2 document(s) listed" in said
    assert "Account 3 (tab 3): 2 document(s) listed" in said


def test_two_accounts_with_one_document_alike_each_keep_their_own(home):
    b = home.bank
    b.by_account[OWN]["postbox"] = [statement("O1", 1)]
    b.by_account[MIA]["postbox"] = [statement("M1", 1)]
    b.by_account[LEO]["postbox"] = [statement("L1", 1)]
    assert home.run_all()[0] == 0
    assert sorted(home.held().values()) == ["L1", "M1", "O1"]
    names = {Path(p).name for p in home.files()}
    assert len(names) == 1     # one name, three folders, no (2)
    assert home.run_all()[0] == 0 and home.bank.fetched == []


def test_documents_saved_before_tabs_are_neither_fetched_again_nor_renamed(home):
    """An install that read only the first account (every run before #169),
    then the same Postbox with the children's tabs beside it."""
    home.bank.apply_filter = False
    accounts = home.bank.accounts
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1), statement("O1b", 1)]
    home.bank.by_account[OWN]["archive"] = [tax("O2", 2019)]
    assert home.run_all()[0] == 0
    before = home.files()
    before_keys = sorted(home.held())
    home.bank.accounts = accounts
    home.bank.by_account[MIA]["postbox"] = [statement("M1", 1)]
    code, said = home.run_all()
    assert code == 0, said
    assert home.bank.fetched == ["M1"]
    after = home.files()
    assert {p: w for p, w in after.items() if w != "M1"} == before
    assert sorted(k for k in home.held() if not k.startswith("@")) == before_keys
    # Rename's plan moves nothing, the account's own folder included.
    app = docs.App(docs.build_parser().parse_args(["--config", str(home.cfg)]))
    plan = renaming.run_for(app, apply_changes=False, say=lambda *_: None)
    assert not list(getattr(plan, "planned", []) or []) and not getattr(plan, "renamed", 0)
    assert home.files() == after


def test_rename_keeps_a_childs_file_in_its_accounts_folder(home, monkeypatch):
    three_accounts(home)
    assert home.run_all()[0] == 0
    # A naming pattern with a folder of its own, after the account's.
    monkeypatch.setattr(core_storage, "_FILENAME_PATTERN", "{year}/{date} {summary}")
    app = docs.App(docs.build_parser().parse_args(["--config", str(home.cfg), "--rename",
                                                   "--apply"]))
    monkeypatch.setattr(core_storage, "_FILENAME_PATTERN", "{year}/{date} {summary}")
    renaming.run_for(app, apply_changes=True, say=lambda *_: None)
    files = home.files()
    mia = [p for p, w in files.items() if w in ("M1", "M2")]
    assert len(mia) == 2 and all(p.startswith("Kontoauszuege/Mia Muster/20") for p in mia), mia
    own = [p for p, w in files.items() if w == "O1"]
    assert own and own[0].startswith("Kontoauszuege/2026/")


def test_the_archive_of_each_account_is_read_behind_its_own_tab(home):
    b = home.bank
    b.by_account[MIA]["archive"] = [tax("M9", 2018)]
    assert home.run_all()[0] == 0
    assert home.files() == {next(iter(home.files())): "M9"}
    assert next(iter(home.files())).startswith("Steuerbescheinigungen/Mia Muster/")
    home.configure(read_archive=False)
    assert home.run_all()[0] == 0
    assert all(not u.startswith(ARCHIVE) for u in home.bank.gotos)


def test_an_empty_account_is_read_as_empty_right_after_its_tab_is_followed(home):
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    code, said = home.run_all()
    assert code == 0, said
    assert "Account 2 (tab 2): 0 document(s) listed" in said


# -- the account shown must be the one followed -----------------------------------

@pytest.mark.parametrize("mark", ["class", "aria-selected", "aria-current", "superset"])
def test_each_way_the_selected_tab_is_marked_is_read(home, mark):
    three_accounts(home)
    home.bank.mark = mark
    assert home.run("--discover")[0] == 0
    assert len(home.store("discovery.json")) == 7


@pytest.mark.parametrize("mark", ["none", "two"])
def test_a_selected_tab_that_cannot_be_told_reads_only_the_home_account_and_says_so(
        home, mark):
    three_accounts(home)
    home.bank.mark = mark
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "which account tab is selected cannot be told")


def test_a_tab_that_opens_another_account_stops_the_listing(home):
    three_accounts(home)
    home.bank.lands = {MIA: LEO}
    code, said = home.run("--discover")
    assert code == 1 and home.store("discovery.json") == {}
    assert "the account shown is not the one whose tab was followed" in home.why
    assert names_said(said) == []


def test_tabs_shown_in_another_order_after_a_tab_is_followed_stop_the_listing(home):
    three_accounts(home)
    home.bank.order_after_follow = [MIA, OWN, LEO]
    code, said = home.run("--discover")
    assert code == 1 and home.store("discovery.json") == {}


def test_a_download_whose_tab_now_opens_another_account_saves_nothing(home):
    three_accounts(home)
    assert home.run("--discover")[0] == 0
    home.bank.lands = {MIA: LEO}
    code, said = home.run("--resume")
    assert not any(w in ("M1", "M2", "L1", "L2") and p.startswith("Kontoauszuege/Mia")
                   for p, w in home.files().items())
    assert "M1" not in home.bank.fetched and "M2" not in home.bank.fetched
    assert all(not ("Leo" in p and w.startswith("M")) for p, w in home.files().items())
    assert names_said(said) == []


def test_a_tab_link_is_read_from_the_page_each_time(home):
    three_accounts(home)
    assert home.run_all()[0] == 0
    for name in ("discovery.json", "progress.json"):
        assert "x=tab" not in (home.out / name).read_text(encoding="utf-8")
    assert "x=tab" not in home.everything_said()


# -- the home account is remembered -------------------------------------------------

def test_a_postbox_that_opens_on_another_account_than_before_stops(home):
    three_accounts(home)
    assert home.run("--discover")[0] == 0
    remembered = json.loads((home.out / docs.ACCOUNTS_FILE).read_text(encoding="utf-8"))
    assert re.fullmatch(r"[0-9a-f]{32}", remembered["home"])
    assert re.fullmatch(r"[0-9a-f]{32}", remembered["salt"])
    # Salted, so the fingerprint is no lookup of a name.
    assert remembered["home"] != site.tab_digest(OWN, "0" * 32)
    assert names_said(json.dumps(remembered)) == []
    # ING now opens Mia's account on the plain address.
    b = home.bank
    b.accounts = [MIA, OWN, LEO]
    b.by_account = {MIA: b.by_account[MIA], OWN: b.by_account[OWN], LEO: b.by_account[LEO]}
    known = home.store("discovery.json")
    code, said = home.run_all()
    assert code == 1 and home.bank.fetched == []
    assert home.store("discovery.json") == known
    assert "opens on another account than it did before" in home.why
    assert names_said(said) == []


def test_the_home_account_seen_first_is_written_once_and_kept(home):
    three_accounts(home)
    assert home.run("--discover")[0] == 0
    first = (home.out / docs.ACCOUNTS_FILE).read_text(encoding="utf-8")
    assert home.run("--discover")[0] == 0
    assert (home.out / docs.ACCOUNTS_FILE).read_text(encoding="utf-8") == first


def test_a_postbox_of_one_account_writes_no_home_and_reads_as_always(home):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    code, said = home.run_all()
    assert code == 0 and not (home.out / docs.ACCOUNTS_FILE).exists()
    assert "accounts as tabs" not in said
    assert home.bank.tab_gotos == []


# -- what is not an account tab -----------------------------------------------------

@pytest.mark.parametrize("labels,why", [
    ([OWN, MIA, MIA], "two account tabs carry the same name"),
    ([OWN, "Mia:Muster", "Mia/Muster"], "two account tabs carry the same name"),
    ([OWN, "mia muster", "Mia Muster"], "two account tabs carry the same name"),
    ([OWN, "Weiteres Konto hinzufügen"], "a link that is not an account's"),
    ([OWN, "Konto eröffnen"], "a link that is not an account's"),
    ([OWN, "..."], "leaves no folder name"),
    ([OWN, ""], "carries no name"),
    ([OWN, "x" * 121], "carries no name"),
])
def test_tabs_this_app_does_not_read_as_accounts_leave_only_the_home_account_read(
        home, labels, why):
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.labels_shown = labels
    code, said = home.run("--discover")
    assert code == 0, said
    assert why in said
    home_only(home, said, "")


def test_more_tabs_than_this_app_reads_leave_only_the_home_account_read(home):
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.labels_shown = [OWN] + ["Kind %d" % n for n in range(20)]
    code, said = home.run("--discover")
    assert code == 0 and "more account tabs than this app reads" in said
    home_only(home, said, "")


def test_two_tab_bars_leave_only_the_home_account_read(home):
    home.configure(read_marked_account_row=True)
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.bars = 2
    code, said = home.run("--discover")
    assert code == 0 and "more than one row of account tabs" in said
    home_only(home, said, "")


@pytest.mark.parametrize("first", [True, False])
def test_a_second_row_of_two_links_none_selected_is_passed_over_for_the_account_row(home, first):
    """MelleD's Postbox (#169): a row of 2 links with none selected beside
    the 3-link row with one selected, which is the account switcher."""
    home.configure(read_marked_account_row=True)
    three_accounts(home)
    home.bank.extra_rows = [(2, 0)]
    home.bank.extra_first = first
    code, said = home.run_all()
    assert code == 0, said
    assert "Only the account the Postbox opens on was read" not in said
    assert home.bank.tab_gotos
    assert sorted(home.files().values()) == ["L1", "L2", "M1", "M2", "O1", "O2", "O3"]
    assert not any("side" in url for url in home.bank.gotos)
    # The row passed over is said, never left in silence (review of #169).
    assert "ING also showed another row of links beside the account tabs" in said


@pytest.mark.parametrize("button_rows", [1, None])
def test_a_row_of_buttons_beside_two_rows_still_leaves_only_the_home_account_read(
        home, button_rows):
    home.configure(read_marked_account_row=True)
    three_accounts(home)
    home.bank.extra_rows = [(2, 0)]
    home.bank.button_rows = button_rows
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")


def test_one_row_of_accounts_says_nothing_of_rows_passed_over(home):
    three_accounts(home)
    code, said = home.run_all()
    assert code == 0, said
    assert "ING also showed" not in said


def test_a_filter_row_marking_its_current_link_is_never_read_as_accounts(home):
    """An account row marking none beside a row that filters the list and
    marks its current link (review of #169) leaves the home account read
    and says why, and no filter link is followed."""
    home.configure(read_marked_account_row=True)
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.answer = {"list": True, "loose": 0, "found": 2, "buttons": 0, "buttonRows": 0,
                        "scripts": 0, "bars": [
        {"count": 3, "tabs": [_pill(OWN, POSTBOX + "?x=a1"), _pill(MIA, POSTBOX + "?x=a2"),
                              _pill(LEO, POSTBOX + "?x=a3")]},
        {"count": 3, "tabs": [_pill("Alle", POSTBOX + "?x=f1", True),
                              _pill("Ungelesen", POSTBOX + "?x=f2"),
                              _pill("Gelesen", POSTBOX + "?x=f3")]}]}
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")
    assert not home.bank.tab_gotos
    assert "ING also showed" not in said


def _marked_row_page(home):
    """MelleD's Postbox (#169): a row of 2 links none selected beside the
    3-link account row with one selected, 2 script links, no button row."""
    three_accounts(home)
    home.bank.extra_rows = [(2, 0)]
    home.bank.loose = 0


@pytest.mark.parametrize("setting", [False, None, "true", 1, "yes", [True]])
def test_the_marked_row_is_not_read_unless_the_setting_is_true_and_the_row_is_said(home, setting):
    _marked_row_page(home)
    if setting is not None:
        home.configure(read_marked_account_row=setting)
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")
    assert "One of the rows of links shows exactly one link selected" in said
    assert "read_marked_account_row" in said
    assert not home.bank.tab_gotos


def test_a_tab_whose_page_moves_on_to_a_subdomain_is_blocked_too(home):
    """Only the banking host itself, never a subdomain of it (review of
    #169), as the landing check holds a page to."""
    three_accounts(home)
    home.bank.redirect_off = "https://elsewhere.banking.ing.de/app/postbox"
    code, said = home.run("--discover")
    assert code == 1, said
    assert home.bank.off_host_requests == []
    assert "an account tab opened another page" in home.why


def test_a_frame_of_another_host_inside_a_followed_tab_is_left_to_load(home):
    """A frame of another host (a consent box, say) inside a tab's page is
    the page's as ever, never a page this app opened (review of #169)."""
    three_accounts(home)
    home.bank.frame_off = "https://consent.example.net/frame"
    code, said = home.run_all()
    assert code == 0, said
    assert home.stopped is None and "could not be read whole" not in said
    assert home.bank.frame_requests
    assert sorted(home.files().values()) == ["L1", "L2", "M1", "M2", "O1", "O2", "O3"]


def test_no_hint_of_the_setting_when_the_row_would_then_be_refused(home):
    """The hint is offered only for a row the setting would read, not one
    whose names would then be refused (review of #169)."""
    _marked_row_page(home)
    home.bank.labels_shown = [OWN, MIA, MIA]
    code, said = home.run("--discover")
    assert code == 0, said
    assert "read_marked_account_row" not in said


def test_the_marked_row_is_read_when_the_setting_is_true(home):
    _marked_row_page(home)
    home.configure(read_marked_account_row=True)
    code, said = home.run_all()
    assert code == 0, said
    assert "One of the rows of links shows exactly one link selected" not in said
    assert sorted(home.files().values()) == ["L1", "L2", "M1", "M2", "O1", "O2", "O3"]


def test_no_hint_of_the_setting_when_no_row_would_have_been_chosen(home):
    three_accounts(home)
    home.bank.extra_rows = [(2, 1)]
    code, said = home.run("--discover")
    assert code == 0, said
    assert "read_marked_account_row" not in said


def test_the_failure_file_of_a_refused_marked_row_is_the_same_with_the_setting_off(home):
    _marked_row_page(home)
    home.run("--discover")
    assert failure_file(home)["extra"]["tabs"]["why"] == "two rows of account tabs"


def test_a_tab_whose_page_moves_on_to_another_host_is_blocked_before_any_request(home):
    three_accounts(home)
    home.bank.redirect_off = "https://evil.example.org/phish"
    code, said = home.run("--discover")
    assert code == 1, said
    assert home.bank.off_host_requests == []
    assert "an account tab opened another page" in home.why
    assert home.bank.routed is None


@pytest.mark.parametrize("rows", [
    [(2, 1)],            # two rows, each with one selected link
    [(3, 1)],
    [(3, 1), (2, 0)],    # a second row with one selected, and a third none
    [(2, 0), (2, 1)],    # two rows are so
])
def test_several_rows_with_one_selected_or_none_still_leave_only_the_home_account_read(
        home, rows):
    home.configure(read_marked_account_row=True)
    three_accounts(home)
    home.bank.extra_rows = rows
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")
    assert failure_file(home)["extra"]["tabs"]["why"] == "two rows of account tabs"


def test_a_row_selected_by_class_and_a_stray_row_with_one_marked_link_still_refuse(home):
    home.configure(read_marked_account_row=True)
    three_accounts(home)
    home.bank.mark = "superset"
    home.bank.extra_rows = [(2, 1)]
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")


def test_a_row_selected_by_class_beside_a_row_with_none_selected_is_read(home):
    home.configure(read_marked_account_row=True)
    three_accounts(home)
    home.bank.mark = "superset"
    home.bank.extra_rows = [(2, 0)]
    code, said = home.run_all()
    assert code == 0 and "Only the account the Postbox opens on was read" not in said, said
    assert home.bank.tab_gotos


def test_a_row_kept_short_of_its_links_beside_a_marked_row_still_refuses(home):
    home.configure(read_marked_account_row=True)
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    n = site._MAX_TABS + 2
    long_row = [_pill("Konto %d" % k, POSTBOX + "?x=l%d" % k, k == n - 1) for k in range(n)]
    home.bank.answer = {"list": True, "loose": 0, "found": 2, "buttons": 0, "buttonRows": 0,
                        "scripts": 0, "bars": [
        {"count": n, "tabs": long_row[:site._MAX_TABS + 1]},
        {"count": 2, "tabs": [_pill(MIA, POSTBOX + "?x=s1", True), _pill(LEO, POSTBOX + "?x=s2")]}]}
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")


def test_links_outside_the_rows_beside_two_rows_still_refuse(home):
    home.configure(read_marked_account_row=True)
    three_accounts(home)
    home.bank.extra_rows = [(2, 0)]
    home.bank.loose = 1
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")


def test_two_rows_none_of_them_selected_still_leave_only_the_home_account_read(home):
    home.configure(read_marked_account_row=True)
    three_accounts(home)
    home.bank.mark = "none"
    home.bank.extra_rows = [(2, 0)]
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")


def test_a_childs_tab_read_with_an_unread_count_keeps_its_key_and_folder(home):
    home.bank.by_account[MIA]["postbox"] = [statement("M1", 1)]
    assert home.run_all()[0] == 0
    first = home.files()
    home.bank.labels_shown = [OWN, MIA + " (3)", LEO + " (ausgewählt)"]
    home.bank.by_account[MIA]["postbox"].append(statement("M2", 2))
    code, said = home.run_all()
    assert code == 0, said
    assert home.bank.fetched == ["M2"]
    assert all(p.startswith("Kontoauszuege/Mia Muster/") for p in home.files()), home.files()
    assert set(first) <= set(home.files())


def test_a_tab_name_the_folder_rule_would_change_again_is_not_an_account_folder(home):
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.labels_shown = [OWN, "Con.x"]
    code, said = home.run("--discover")
    assert code == 0 and "leaves no folder name" in said
    home_only(home, said, "")


def test_tabs_gone_after_a_home_account_was_remembered_stop_and_say_how_to_go_on(home):
    """A hidden tab or a bar drawn late reads as no bar, and the signed-in
    site may still show the account an earlier run followed, so a page with
    no tabs is not read as yours once tabs were read."""
    three_accounts(home)
    assert home.run("--discover")[0] == 0
    known = home.store("discovery.json")
    home.bank.bars = 0
    code, said = home.run("--discover")
    assert code == 1 and home.store("discovery.json") == known
    assert "the Postbox showed no account tabs where it showed them before" in home.why
    assert "take ing-accounts.json out of the output folder" in said
    # Taken out, the Postbox of one account reads as it always did.
    (home.out / docs.ACCOUNTS_FILE).unlink()
    code, said = home.run("--discover")
    assert code == 0, said


def test_tabs_unreadable_once_an_account_tab_was_read_stop_rather_than_read_as_yours(home):
    """Once tabs were read, a page whose tabs cannot be read may show
    another account, so its list is not read as the home account's."""
    three_accounts(home)
    assert home.run("--discover")[0] == 0
    home.bank.mark = "none"
    code, said = home.run("--resume")
    assert home.stopped is not None
    assert home.bank.fetched == []
    assert home.files() == {}
    assert "which account tab is selected cannot be told" in home.why


def test_after_a_tab_was_followed_a_list_with_no_tabs_is_not_read_as_yours(home):
    """A child's document fetched, then the Postbox shows no tabs at all.
    The site may still show the child, so the next document, your own, is
    not read from it."""
    b = home.bank
    b.accounts = [OWN, MIA]
    b.by_account = {OWN: {"postbox": [statement("O1", 1)], "archive": []},
                    MIA: {"postbox": [statement("M1", 5)], "archive": []}}
    assert home.run("--discover")[0] == 0

    def tabs_gone(bank):
        bank.bars = 0
    b.at_fetch["M1"] = tabs_gone
    home.run("--resume")
    assert home.stopped is not None and not home.listed_whole()
    assert b.fetched == ["M1"]
    assert home.files() == {} and home.held() == {}
    assert "O1" not in home.files().values() and "O1" not in b.fetched


@pytest.mark.parametrize("shown,name", [
    ("Mia Muster (3)", "Mia Muster"), ("Mia Muster [12 neue]", "Mia Muster"),
    ("Mia Muster (ausgewählt)", "Mia Muster"), ("Mia Inaktiv", "Mia Inaktiv"),
    ("Max Proaktiv", "Max Proaktiv"), ("Leo Current", "Leo Current"),
    ("Depot aktiv", "Depot aktiv"), ("Konto 2", "Konto 2"), ("(3)", "(3)"),
])
def test_only_a_count_or_selected_word_in_brackets_comes_off_a_tabs_name(shown, name):
    assert site.tab_label(shown) == name


def test_a_childs_document_that_fails_leaves_no_name_in_the_log(home, caplog):
    home.bank.by_account[MIA]["postbox"] = [statement("M1", 1)]
    home.bank.answer_with["M1"] = "page"
    with caplog.at_level("INFO"):
        code, said = home.run_all()
    assert home.failed()
    logs = "\n".join(r.getMessage() for r in caplog.records)
    assert "Document download failed: RuntimeError" in logs
    assert "@(account tab):" not in logs
    assert all(record.exc_info is None for record in caplog.records)
    assert names_said(logs) == [] and names_said(said) == []


@pytest.mark.parametrize("href", [
    "https://evil.example/app/postbox/postbox?x=tab1-1",
    "http://banking.ing.de/app/postbox/postbox?x=tab1-1",
    "https://banking.ing.de/app/obligo?x=tab1-1",
    "https://banking.ing.de/app/postbox/postbox_archiv?x=tab1-1",
    "https://banking.ing.de/app/postbox/postbox",
    "https://banking.ing.de/app/postbox/postbox?x=tab1-1-archivieren",
    "https://banking.ing.de/app/postbox/postbox?x=delete-1",
    "https://user@banking.ing.de/app/postbox/postbox?x=tab1-1",
])
def test_a_tab_link_this_app_does_not_follow_stops_that_list_unopened(home, href):
    home.bank.by_account[MIA]["postbox"] = [statement("M1", 1)]
    home.bank.hrefs = {MIA: href}
    code, said = home.run("--discover")
    assert code == 1 and home.store("discovery.json") == {}
    assert "an account tab links to an address this app does not follow" in home.why
    assert home.bank.tab_gotos == []
    assert href == POSTBOX or href not in home.bank.gotos


# -- privacy --------------------------------------------------------------------------

def test_no_tab_name_reaches_the_screen_the_log_or_a_failure_file(home):
    three_accounts(home)
    code, said = home.run_all()
    assert code == 0
    home.bank.lands = {LEO: MIA}
    site._listing.clear()
    code2, said2 = home.run("--discover")
    assert code2 == 1
    assert names_said(said) == [] and names_said(said2) == []
    # The records, their backups and new-this-run.txt name the folders the
    # files are in, as they always name each file. Nothing else does: the
    # logs, the failure file, the run summary and the remembered home.
    records = ("discovery.json", "progress.json", "new-this-run.txt")
    leaks = [p.name for p in home.out.rglob("*")
             if p.is_file() and p.suffix in (".log", ".txt", ".json")
             and p.name not in records and "Backups" not in p.parts
             and names_said(p.read_text(encoding="utf-8", errors="replace"))]
    assert leaks == []
    assert list((home.out / "Diagnostics").glob("failure-*.json"))


# -- the account's folder --------------------------------------------------------------

def test_a_childs_document_whose_folder_leaves_no_room_is_not_saved_with_the_home_files(
        home, monkeypatch):
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.by_account[MIA]["postbox"] = [statement("M1", 2)]
    # A path limit the account's folder does not fit under, though the name
    # alone does, so the naming core files the name in the folder of its kind.
    real = core_storage.filing_folder

    def no_room(directory, filename, max_path_length=240):
        return Path(directory)
    monkeypatch.setattr(core_storage, "filing_folder", no_room)
    code, said = home.run_all()
    monkeypatch.setattr(core_storage, "filing_folder", real)
    assert "M1" not in home.files().values()
    assert any("account's folder could not be used" in n for n in home.failed())
    assert "O1" in home.files().values()


# -- ING's section switch is not a row of account tabs (OberstK, #169) ------------------

SWITCH = ["Post-Box", "Benachrichtigungen"]


def no_section_followed(home):
    assert all("x=sec" not in u for u in home.bank.gotos + home.bank.tab_gotos)


def failure_file(home) -> dict:
    found = sorted((home.out / "Diagnostics").glob("failure-*.json"))
    assert found
    return json.loads(found[-1].read_text(encoding="utf-8"))


def test_a_run_beside_a_section_switch_files_every_account_in_its_own_folder(home):
    three_accounts(home)
    home.bank.sections = [SWITCH]
    code, said = home.run_all()
    assert code == 0 and home.stopped is None, said
    files = home.files()
    assert {w for p, w in files.items() if p.startswith("Kontoauszuege/Mia Muster/")} == \
        {"M1", "M2"}
    assert {w for p, w in files.items() if p.startswith("Kontoauszuege/Leo Muster/")} == \
        {"L1", "L2"}
    assert sorted(files.values()) == ["L1", "L2", "M1", "M2", "O1", "O2", "O3"]
    assert "ING shows 3 accounts as tabs" in said
    assert "Only the account the Postbox opens on was read" not in said
    no_section_followed(home)


def test_a_postbox_of_one_account_with_a_section_switch_files_nothing_under_a_section(home):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.sections = [SWITCH]
    code, said = home.run_all()
    assert code == 0, said
    assert home.files() and all("Benachrichtigungen" not in p and "Post-Box" not in p
                                for p in home.files())
    assert not any(p.is_dir() and p.name in SWITCH for p in home.out.rglob("*"))
    assert not (home.out / docs.ACCOUNTS_FILE).exists()
    assert "accounts as tabs" not in said and "Only the account" not in said
    no_section_followed(home)


@pytest.mark.parametrize("child", ["Archivald Muster", "Postbote Muster"])
def test_a_child_named_with_a_section_word_inside_is_still_an_account(home, child):
    home.bank.accounts = [OWN, child]
    home.bank.by_account = {OWN: {"postbox": [statement("O1", 1)], "archive": []},
                            child: {"postbox": [statement("C1", 2)], "archive": []}}
    home.bank.sections = [SWITCH]
    code, said = home.run_all()
    assert code == 0, said
    assert [p for p, w in home.files().items() if w == "C1"][0].startswith(
        "Kontoauszuege/%s/" % child)


def test_a_section_switch_alone_after_tabs_were_read_stops_as_no_tabs_do(home):
    three_accounts(home)
    assert home.run("--discover")[0] == 0
    known = home.store("discovery.json")
    home.bank.accounts = [OWN]
    home.bank.sections = [SWITCH]
    code, said = home.run_all()
    assert code == 1 and home.store("discovery.json") == known
    assert "the Postbox showed no account tabs where it showed them before" in home.why
    assert home.bank.fetched == [] and home.files() == {}
    no_section_followed(home)


def test_resume_beside_a_section_switch_fetches_nothing_twice_and_keeps_the_true_home(home):
    three_accounts(home)
    home.bank.sections = [SWITCH]
    home.bank.answer_with["M1"] = "failed"
    home.run_all()
    del home.bank.answer_with["M1"]
    before = home.files()
    assert "M1" not in before.values()
    code, said = home.run("--resume")
    assert code == 0, said
    after = home.files()
    assert {p: w for p, w in after.items() if p in before} == before
    assert sorted(after.values()) == ["L1", "L2", "M1", "M2", "O1", "O2", "O3"]
    assert home.bank.fetched == ["M1"]
    remembered = json.loads((home.out / docs.ACCOUNTS_FILE).read_text(encoding="utf-8"))
    assert remembered["home"] == site.tab_digest(OWN, remembered["salt"])
    assert all(remembered["home"] != site.tab_digest(w, remembered["salt"]) for w in SWITCH)
    no_section_followed(home)


def test_signed_out_beside_a_section_switch_is_never_read_as_no_tabs(home):
    three_accounts(home)
    home.bank.sections = [SWITCH]
    home.bank.signs_out_at = ARCHIVE
    code, said = home.run("--discover")
    assert isinstance(home.stopped, SystemExit) and code == 0
    assert "!! ING answered the list as signed out, so this run stops here." in said
    assert home.store("discovery.json") == {}


@pytest.mark.parametrize("word", ["Post-Box", "Benachrichtigungen", "POSTBOX"])
def test_a_home_remembered_as_a_section_word_by_0_71_0_is_replaced_not_stopped_on(home, word):
    """0.71.0 read a one-account page's section switch as its tabs and may
    have remembered a section word as the home account."""
    salt = "ab" * 16
    home.out.mkdir(parents=True, exist_ok=True)
    (home.out / docs.ACCOUNTS_FILE).write_text(
        json.dumps({"home": site.tab_digest(word, salt), "salt": salt}) + "\n", encoding="utf-8")
    old = home.out / "Kontoauszuege" / "Benachrichtigungen"
    old.mkdir(parents=True)
    (old / "kept.pdf").write_bytes(b"%PDF-1.4 kept")
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.sections = [SWITCH]
    code, said = home.run_all()
    assert code == 0 and home.stopped is None, said
    assert home.bank.fetched == ["O1"]
    assert "where it showed them before" not in said and "Only the account" not in said
    assert (old / "kept.pdf").read_bytes() == b"%PDF-1.4 kept"
    # The children's tabs show up later, and the true home replaces the word.
    home.bank.accounts = [OWN, MIA, LEO]
    home.bank.by_account[MIA]["postbox"] = [statement("M1", 2)]
    code, said = home.run_all()
    assert code == 0, said
    remembered = json.loads((home.out / docs.ACCOUNTS_FILE).read_text(encoding="utf-8"))
    assert remembered == {"home": site.tab_digest(OWN, salt), "salt": salt}
    assert (old / "kept.pdf").read_bytes() == b"%PDF-1.4 kept"


def test_a_home_remembered_as_another_name_still_stops(home):
    salt = "cd" * 16
    home.out.mkdir(parents=True, exist_ok=True)
    (home.out / docs.ACCOUNTS_FILE).write_text(
        json.dumps({"home": site.tab_digest("Post Office Muster", salt), "salt": salt}) + "\n",
        encoding="utf-8")
    three_accounts(home)
    home.bank.sections = [SWITCH]
    code, said = home.run_all()
    assert code == 1 and home.bank.fetched == []
    assert "opens on another account than it did before" in home.why


@pytest.mark.parametrize("setup,why,code", [
    (lambda b: setattr(b, "bars", 2), "more than one row of account tabs",
     "two rows of account tabs"),
    (lambda b: setattr(b, "labels_shown", [OWN] + ["Kind %d" % n for n in range(20)]),
     "more account tabs than this app reads", "more tabs than read"),
    (lambda b: setattr(b, "labels_shown", [OWN, "Konto hinzufügen"]),
     "a link that is not an account's", "a tab not an account"),
    (lambda b: setattr(b, "labels_shown", [OWN, ""]), "carries no name", "a tab with no name"),
    (lambda b: setattr(b, "labels_shown", [OWN, "..."]), "leaves no folder name",
     "a tab with no folder name"),
    (lambda b: setattr(b, "labels_shown", [OWN, MIA, MIA]), "carry the same name",
     "two tabs with one name"),
    (lambda b: setattr(b, "mark", "none"), "selected cannot be told", "selected tab not known"),
    (lambda b: setattr(b, "answer", {"list": True, "loose": 0, "found": "1", "bars": []}),
     "a shape this app does not read", "answer of another shape"),
])
def test_the_failure_file_of_a_tab_stop_says_which_and_counts_the_bars(home, setup, why, code):
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.sections = [SWITCH]
    setup(home.bank)
    ran, said = home.run("--discover")
    assert ran == 0 and why in said, said
    report = failure_file(home)
    assert report["step"] == "read the account tabs"
    assert report["reason"] == "the account tabs could not be read"
    tabs = report["extra"]["tabs"]
    assert tabs["why"] == code
    if code != "answer of another shape":
        assert tabs["section_rows"] == 1
        assert isinstance(tabs["rows"], int) and tabs["rows"] >= 1
        assert all(isinstance(n, int) for n in tabs["links_per_row"] + tabs["marked_per_row"])
        assert len(tabs["links_per_row"]) == len(tabs["marked_per_row"]) == tabs["rows"]
    text = json.dumps(report)
    assert names_said(text) == [] and "Post-Box" not in text and "x=sec" not in text


def test_the_failure_file_of_a_stopped_list_carries_the_tab_why(home):
    three_accounts(home)
    assert home.run("--discover")[0] == 0
    home.bank.accounts = [OWN]
    home.bank.sections = [SWITCH]
    code, said = home.run("--discover")
    assert code == 1
    report = failure_file(home)
    assert report["reason"] == "the list stopped partway"
    assert report["extra"]["tabs"]["why"] == "tabs gone"
    assert report["extra"]["tabs"]["section_rows"] == 1
    assert report["extra"]["tabs"]["rows"] == 0


@pytest.mark.parametrize("switch", [SWITCH, ["2 Post-Box", "Ungelesene Benachrichtigungen"]])
def test_no_tab_name_reaches_any_file_beside_a_section_switch(home, switch):
    three_accounts(home)
    home.bank.sections = [switch]
    assert home.run_all()[0] == 0
    home.bank.lands = {LEO: MIA}
    site._listing.clear()
    code, said = home.run("--discover")
    assert code == 1 and names_said(said) == []
    records = ("discovery.json", "progress.json", "new-this-run.txt")
    leaks = [p.name for p in home.out.rglob("*")
             if p.is_file() and p.suffix in (".log", ".txt", ".json")
             and p.name not in records and "Backups" not in p.parts
             and names_said(p.read_text(encoding="utf-8", errors="replace"))]
    assert leaks == []
    assert failure_file(home)["extra"]["tabs"]["why"] == "another account shown"


# -- the review of F1 ------------------------------------------------------------------

@pytest.mark.parametrize("label", ["Benachrichtigungen 3", "Post-Box ausgewählt",
                                   "Post‑Box", "Post‐Box", "Post‒Box",
                                   "Post­Box", "Archiv (2)", "NACHRICHTEN selected",
                                   "Postfach aktiv"])
def test_a_section_word_with_a_badge_a_selected_word_or_another_hyphen_is_a_section(label):
    assert site.is_section(site.tab_label(label))
    assert site.is_section(site.tab_label(label.upper()))
    assert site.is_section(site.tab_label(label.lower()))


@pytest.mark.parametrize("label", [OWN, MIA, "Archivald Muster", "Postbote Muster", "Mia 3",
                                   "Nachrichten Muster", "Konto 2", "Lena Post", "Ida Archiv-Muster",
                                   "Tom Box"])
def test_an_account_name_is_never_a_section(label):
    assert not site.is_section(site.tab_label(label))


@pytest.mark.parametrize("switch", [["Benachrichtigungen 3", "Post-Box ausgewählt"],
                                    ["Post‑Box", "Benachrichtigungen"]])
def test_a_one_account_postbox_whose_switch_carries_a_badge_reads_only_that_account(
        home, switch):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.sections = [switch]
    code, said = home.run_all()
    assert code == 0, said
    assert list(home.files().values()) == ["O1"]
    assert all("/" not in p.split("Kontoauszuege/", 1)[1] for p in home.files())
    assert "Only the account" not in said
    no_section_followed(home)


def test_a_row_of_names_with_a_section_word_says_those_accounts_were_not_read(home):
    three_accounts(home)
    home.bank.bars = 0
    home.bank.sections = [[MIA, LEO, "Archiv"]]
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "a row of account tabs also holds a link to a Postbox section")
    tabs = failure_file(home)["extra"]["tabs"]
    assert tabs["why"] == "a section link in a tab row"
    assert tabs["section_rows"] == 1 and tabs["section_rows_with_names"] == 1
    no_section_followed(home)


def test_a_tab_stop_during_a_download_carries_the_tab_why_in_its_failure_file(home):
    three_accounts(home)
    assert home.run("--discover")[0] == 0
    assert not list((home.out / "Diagnostics").glob("failure-*.json"))
    home.bank.lands = {MIA: LEO}
    home.run("--resume")
    report = failure_file(home)
    assert report["step"] == "read the documents list again"
    assert report["reason"] == "the list stopped partway"
    assert report["extra"]["tabs"]["why"] == "another account shown"
    assert names_said(json.dumps(report)) == []


def test_documents_0_71_0_listed_under_a_section_are_left_out_and_said_once(home):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    assert home.run("--discover")[0] == 0
    # What 0.71.0 recorded when it followed "Benachrichtigungen" as a tab.
    known = home.store("discovery.json")
    (key, rec), = known.items()
    old = dict(rec, tab="Benachrichtigungen", account_folder="Benachrichtigungen",
               title="Kontoauszug Monatsende", date="2025-09-28")
    known["@Benachrichtigungen:" + key.replace("2026-01-28", "2025-09-28")] = old
    (home.out / "discovery.json").write_text(json.dumps(known), encoding="utf-8")
    for flags in (("--resume",), ("--all", "--yes")):
        code, said = home.run(*flags)
        assert code == 0, said
        assert said.count("an earlier version listed under a Postbox section") == 1
        assert "Nothing of them is fetched or moved" in said
        assert home.failed() == []
    assert home.bank.tab_gotos == [] and "Benachrichtigungen" not in "".join(home.files())
    assert list(home.files().values()) == ["O1"]
    assert any(k.startswith("@Benachrichtigungen:") for k in home.store("discovery.json"))


@pytest.mark.parametrize("label", ["Postfach (Alex)", "Post-Box [Mia Muster]", "Archiv (Leo)",
                                   "Nachrichten (Konto 2)"])
def test_a_section_word_with_a_name_in_brackets_is_not_a_section(label):
    assert not site.is_section(site.tab_label(label))


@pytest.mark.parametrize("label", ["Benachrichtigungen (3)", "Benachrichtigungen [12 neue]",
                                   "Post-Box (ausgewählt)", "Archiv (selected)"])
def test_a_section_word_with_a_count_or_selected_word_in_brackets_is_a_section(label):
    assert site.is_section(label) and site.is_section(site.tab_label(label))


def test_a_row_of_section_words_each_naming_an_account_stops_as_a_mixed_row(home):
    """F1's recheck read this row as accounts. A section word beside a name
    is a row this app cannot tell from the switch, so since H1 it is mixed
    and only the home account is read, with the notice (#169)."""
    first, second = "Postfach (Alex)", "Postfach (Mia)"
    home.bank.accounts = [first, second]
    home.bank.by_account = {first: {"postbox": [statement("O1", 1)], "archive": []},
                            second: {"postbox": [statement("M1", 2)], "archive": []}}
    home.bank.current = first
    home.bank.lists = home.bank.by_account[first]
    code, said = home.run_all()
    assert code == 0, said
    assert ("Only the account the Postbox opens on was read, since a row of account tabs "
            "also holds a link to a Postbox section") in said
    assert "accounts as tabs" not in said
    assert list(home.files().values()) == ["O1"]
    assert all("/" not in p.split("Kontoauszuege/", 1)[1] for p in home.files())
    assert home.bank.tab_gotos == []


# -- H1, a section word as a whole token of a label (OberstK, #169) --------------------

OBERSTK = ["2 Post-Box", "Ungelesene Benachrichtigungen"]
VARIANTS = [OBERSTK, ["Post\u2013Box", "Benachrichtigungen"]]
MIXED = "a row of account tabs also holds a link to a Postbox section"
SECTION_TEXT = ("Post-Box", "Benachrichtigungen", "Ungelesene", "Nachrichten", "x=")


def test_a_run_on_oberstks_page_files_every_account_in_its_own_folder(home):
    three_accounts(home)
    home.bank.sections = [OBERSTK]
    code, said = home.run_all()
    assert code == 0 and home.stopped is None, said
    files = home.files()
    assert {w for p, w in files.items() if p.startswith("Kontoauszuege/Mia Muster/")} == \
        {"M1", "M2"}
    assert {w for p, w in files.items() if p.startswith("Kontoauszuege/Leo Muster/")} == \
        {"L1", "L2"}
    assert sorted(files.values()) == ["L1", "L2", "M1", "M2", "O1", "O2", "O3"]
    assert "Only the account" not in said
    assert not list((home.out / "Diagnostics").glob("failure-*.json"))
    no_section_followed(home)


def test_resume_on_oberstks_page_fetches_nothing_twice_and_keeps_the_true_home(home):
    three_accounts(home)
    home.bank.sections = [OBERSTK]
    assert home.run("--discover")[0] == 0
    home.bank.answer_with["M1"] = "failed"
    home.run_all()
    del home.bank.answer_with["M1"]
    before = home.files()
    assert "M1" not in before.values()
    code, said = home.run("--resume")
    assert code == 0, said
    after = home.files()
    assert {p: w for p, w in after.items() if p in before} == before
    assert sorted(after.values()) == ["L1", "L2", "M1", "M2", "O1", "O2", "O3"]
    assert home.bank.fetched == ["M1"]
    remembered = json.loads((home.out / docs.ACCOUNTS_FILE).read_text(encoding="utf-8"))
    assert remembered["home"] == site.tab_digest(OWN, remembered["salt"])
    assert all(remembered["home"] != site.tab_digest(site.tab_label(w), remembered["salt"])
               for w in OBERSTK)
    no_section_followed(home)


@pytest.mark.parametrize("label", ["2 Post-Box", "(2) Post-Box", "Ungelesene Benachrichtigungen",
                                   "Post-Box aktuelle Seite", "postbox archiv",
                                   "Post-Box Archiv 3", "Postbox Archiv", "POST-BOX ARCHIV",
                                   "Nachrichten (neu)"])
def test_a_label_holding_a_section_word_as_a_token_with_only_badges_is_a_section(label):
    assert site.is_section(site.tab_label(label))
    assert site.is_section(site.tab_label(label.upper()))
    assert site.is_section(site.tab_label(label.lower()))


@pytest.mark.parametrize("dash", ["\u2013", "\u2014", "\u2015", "\u2212"])
def test_post_box_drawn_with_a_dash_is_a_section(dash):
    assert site.is_section(site.tab_label("Post%sBox" % dash))


@pytest.mark.parametrize("dash", ["\u2010", "\u2011", "\u2012", "\u00ad"])
def test_post_box_drawn_with_a_hyphen_f1_folded_is_still_a_section(dash):
    assert site.is_section(site.tab_label("Post%sBox" % dash))


@pytest.mark.parametrize("switch", VARIANTS)
def test_a_postbox_of_one_account_with_a_variant_switch_files_only_its_own(home, switch):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.sections = [switch]
    code, said = home.run_all()
    assert code == 0, said
    assert home.files() == {p: "O1" for p in home.files()} and len(home.files()) == 1
    assert all("/" not in p.split("Kontoauszuege/", 1)[1] for p in home.files())
    words = [w.casefold() for w in ("Post", "Benachrichtigungen", "Ungelesene")]
    assert not any(p.is_dir() and any(w in p.name.casefold() for w in words)
                   for p in home.out.rglob("*"))
    assert not (home.out / docs.ACCOUNTS_FILE).exists()
    assert "Only the account" not in said
    no_section_followed(home)


def stale_0_72_0_install(home, salt):
    """What 0.72.0 left for one account beside OberstK's switch, a home
    remembered as "2 Post-Box", a record pending under "Ungelesene
    Benachrichtigungen" and a file in that folder."""
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    assert home.run("--discover")[0] == 0
    known = home.store("discovery.json")
    (key, rec), = known.items()
    tab = OBERSTK[1]
    known["@%s:" % tab + key.replace("2026-01-28", "2025-09-28")] = dict(
        rec, tab=tab, account_folder=tab, title="Kontoauszug Monatsende", date="2025-09-28")
    (home.out / "discovery.json").write_text(json.dumps(known), encoding="utf-8")
    (home.out / docs.ACCOUNTS_FILE).write_text(
        json.dumps({"home": site.tab_digest(site.tab_label(OBERSTK[0]), salt),
                    "salt": salt}) + "\n", encoding="utf-8")
    old = home.out / "Kontoauszuege" / tab
    old.mkdir(parents=True)
    (old / "kept.pdf").write_bytes(b"%PDF-1.4 kept")
    home.bank.sections = [OBERSTK]
    return old / "kept.pdf"


def test_a_0_72_0_install_that_remembered_a_switch_label_as_home_reads_home(home):
    salt = "ef" * 16
    kept = stale_0_72_0_install(home, salt)
    for flags in (("--all", "--yes"), ("--resume",)):
        code, said = home.run(*flags)
        assert code == 0 and home.stopped is None, said
        assert "where it showed them before" not in said
        assert "opens on another account" not in said
        assert said.count("an earlier version listed under a Postbox section") == 1
        assert home.bank.tab_gotos == []
        assert home.failed() == []
        no_section_followed(home)
    saved = [p for p in home.out.rglob("*.pdf") if p != kept]
    assert [whose(p.read_bytes()) for p in saved] == ["O1"]
    assert all(p.parent.name == "Kontoauszuege" for p in saved)
    assert kept.read_bytes() == b"%PDF-1.4 kept"
    assert any(k.startswith("@%s:" % OBERSTK[1]) for k in home.store("discovery.json"))


@pytest.mark.parametrize("switch", [SWITCH] + VARIANTS)
def test_a_home_remembered_as_another_name_still_stops_beside_any_switch(home, switch):
    salt = "cd" * 16
    home.out.mkdir(parents=True, exist_ok=True)
    (home.out / docs.ACCOUNTS_FILE).write_text(
        json.dumps({"home": site.tab_digest("Post Office Muster", salt), "salt": salt}) + "\n",
        encoding="utf-8")
    three_accounts(home)
    home.bank.sections = [switch]
    code, said = home.run_all()
    assert code == 1 and home.bank.fetched == []
    assert "opens on another account than it did before" in home.why


def test_a_row_of_a_section_label_and_a_name_alone_reads_only_home(home):
    three_accounts(home)
    home.bank.bars = 0
    home.bank.sections = [[OBERSTK[1], MIA]]
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, MIXED)
    tabs = failure_file(home)["extra"]["tabs"]
    assert tabs["why"] == "a section link in a tab row"
    assert tabs["section_labels_per_row"] == [1]
    no_section_followed(home)


@pytest.mark.parametrize("child", ["Nachrichten Muster", "Mia Archiv", "Post-Box Muster",
                                   "Inbox Leo"])
def test_a_child_named_with_a_section_word_as_a_token_is_never_a_section(home, child):
    b = home.bank
    b.accounts = [OWN, MIA, child]
    b.by_account = {OWN: {"postbox": [statement("O1", 1)], "archive": []},
                    MIA: {"postbox": [statement("M1", 2)], "archive": []},
                    child: {"postbox": [statement("C1", 3)], "archive": []}}
    b.sections = [SWITCH]
    code, said = home.run_all()
    assert code == 0, said
    assert "Only the account the Postbox opens on was read, since %s" % MIXED in said
    assert list(home.files().values()) == ["O1"]
    assert all("/" not in p.split("Kontoauszuege/", 1)[1] for p in home.files())
    assert not any(p.is_dir() and p.parent.name == "Kontoauszuege" for p in home.out.rglob("*"))
    assert b.tab_gotos == []
    no_section_followed(home)


@pytest.mark.parametrize("child", ["Lena Post", "Tom Box", "Mia 3", "Konto 2",
                                   "Ida Archiv-Muster"])
def test_a_child_with_no_section_token_is_an_account(home, child):
    home.bank.accounts = [OWN, child]
    home.bank.by_account = {OWN: {"postbox": [statement("O1", 1)], "archive": []},
                            child: {"postbox": [statement("C1", 2)], "archive": []}}
    home.bank.sections = [SWITCH]
    code, said = home.run_all()
    assert code == 0, said
    assert [p for p, w in home.files().items() if w == "C1"][0].startswith(
        "Kontoauszuege/%s/" % site.tab_folder(child))


def test_records_0_72_0_filed_under_a_child_holding_a_section_word_are_kept(home):
    child = "Nachrichten Muster"
    b = home.bank
    b.accounts = [OWN]
    b.by_account[OWN]["postbox"] = [statement("O1", 1)]
    assert home.run("--discover")[0] == 0
    known = home.store("discovery.json")
    (key, rec), = known.items()
    stale = "@%s:" % child + key.replace("2026-01-28", "2025-09-28")
    known[stale] = dict(rec, tab=child, account_folder=child, title="Kontoauszug Monatsende",
                        date="2025-09-28")
    (home.out / "discovery.json").write_text(json.dumps(known), encoding="utf-8")
    b.accounts = [OWN, MIA, child]
    b.by_account = {OWN: b.by_account[OWN], MIA: {"postbox": [], "archive": []},
                    child: {"postbox": [], "archive": []}}
    b.sections = [SWITCH]
    code, said = home.run_all()
    assert "an earlier version listed under a Postbox section" not in said
    assert "Only the account the Postbox opens on was read, since %s" % MIXED in said
    assert stale in home.store("discovery.json")
    assert list(home.files().values()) == ["O1"]
    assert b.tab_gotos == []
    no_section_followed(home)


def test_a_switch_of_unknown_words_says_none_of_its_labels_is_a_section(home):
    three_accounts(home)
    home.bank.sections = [["Einstellungen", "Hilfe"]]
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")
    tabs = failure_file(home)["extra"]["tabs"]
    assert tabs["why"] == "two rows of account tabs" and tabs["rows"] == 2
    assert tabs["section_labels_per_row"] == [0, 0]


def test_no_name_or_section_word_reaches_any_file_beside_a_variant_switch(home):
    child = "Nachrichten Muster"
    b = home.bank
    b.accounts = [OWN, MIA, child]
    b.by_account = {OWN: {"postbox": [statement("O1", 1)], "archive": []},
                    MIA: {"postbox": [statement("M1", 2)], "archive": []},
                    child: {"postbox": [statement("C1", 3)], "archive": []}}
    b.sections = [OBERSTK]
    for flags in (("--discover",), ("--all", "--yes")):
        code, said = home.run(*flags)
        assert code == 0, said
        assert names_said(said) == [] and not any(w in said for w in SECTION_TEXT)
    text = home.everything_said()
    assert names_said(text) == [] and not any(w in text for w in SECTION_TEXT)
    assert failure_file(home)["extra"]["tabs"]["why"] == "a section link in a tab row"


@pytest.mark.parametrize("switch", VARIANTS)
def test_signed_out_beside_a_variant_switch_is_never_read_as_no_tabs(home, switch):
    three_accounts(home)
    home.bank.sections = [switch]
    home.bank.signs_out_at = ARCHIVE
    code, said = home.run("--discover")
    assert isinstance(home.stopped, SystemExit) and code == 0
    assert "!! ING answered the list as signed out, so this run stops here." in said
    assert home.store("discovery.json") == {}


@pytest.mark.parametrize("label", ["99+ Post-Box", "Post-Box 99+"])
def test_a_capped_count_badge_beside_a_section_word_is_a_count(label):
    assert site.is_section(site.tab_label(label))


def test_a_name_beside_a_section_word_and_a_capped_count_is_still_mixed():
    label = site.tab_label("Postbox Mia 99+")
    assert not site.is_section(label) and site.holds_section_word(label)


# -- a Postbox with no account tabs says so, and the bar facts say enough (#169) -------
#
# OberstK's 0.72.0 file counted a row of three links, one marked, and a row
# of two, none marked, that was not his section switch (that switch is
# drawn with ing-button elements and javascript links, which are no row).
# What the second row is was not told, so the failure file now says per row
# what settles it, by number only.

NO_TABS = ("ING showed no account tabs above the Postbox, so the account it opens on was read, "
           "as always. With one account in ING that is all there is and nothing is wrong.")


def test_a_postbox_with_no_account_tabs_says_only_its_own_account_was_read(home):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    code, said = home.run("--discover")
    assert code == 0 and home.stopped is None, said
    assert NO_TABS in said
    assert "Only the account the Postbox opens on was read, since" not in said
    assert not list((home.out / "Diagnostics").glob("failure-*.json"))
    assert names_said(said) == []


def test_no_notice_of_missing_tabs_when_every_tab_is_read(home):
    three_accounts(home)
    code, said = home.run("--discover")
    assert code == 0, said
    assert "ING shows 3 accounts as tabs" in said
    assert NO_TABS not in said


def test_no_notice_of_missing_tabs_when_tabs_are_seen_but_not_read(home):
    three_accounts(home)
    home.bank.bars = 2
    code, said = home.run("--discover")
    assert code == 0, said
    assert "Only the account the Postbox opens on was read, since" in said
    assert NO_TABS not in said


def _pill(label, href, marked=False, classes=("pill",)):
    return {"label": label, "href": href, "marked": marked, "classes": list(classes)}


def test_the_failure_file_says_per_row_what_settles_a_second_row(home):
    """A row of the three accounts and a second row repeating the two the
    Postbox does not open on, drawn another way, as OberstK's counts fit."""
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    own, mia, leo = (POSTBOX + "?x=Qa8zR3", POSTBOX + "?x=Wm4kP9", POSTBOX + "?x=Tc7nB2")
    home.bank.answer = {"list": True, "loose": 1, "found": 2, "bars": [
        {"count": 3, "tabs": [_pill(OWN, own, True, ("pill", "pill--active")),
                              _pill(MIA, mia), _pill(LEO, leo)]},
        {"count": 2, "tabs": [_pill(MIA, mia, True, ("menu-entry",)),
                              _pill(LEO, leo, classes=("menu-entry",))]}]}
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "the Postbox shows more than one row of account tabs")
    tabs = failure_file(home)["extra"]["tabs"]
    assert tabs["why"] == "two rows of account tabs"
    assert tabs["read_on"] == "postbox"
    assert tabs["rows_not_read"] == 1
    assert tabs["links_in_each_row"] == [3, 2]
    assert tabs["marked_in_each_row"] == [1, 1]
    assert tabs["empty_labels_in_each_row"] == [0, 0]
    assert tabs["count_labels_in_each_row"] == [0, 0]
    assert tabs["same_links_in_each_row"] == [2, 2]
    assert tabs["same_labels_in_each_row"] == [2, 2]
    assert tabs["same_classes_in_each_row"] == [0, 0]
    # The stand-in answers no other links, so those facts are left out alone.
    assert (tabs["button_links"], tabs["button_rows"], tabs["script_links"]) == (None,) * 3
    text = json.dumps(failure_file(home))
    for leak in ("Qa8zR3", "Wm4kP9", "Tc7nB2", "pill", "menu-entry", "x="):
        assert leak not in text
    assert names_said(text) == []


def test_the_failure_file_counts_empty_and_count_only_labels_and_alike_rows(home):
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.answer = {"list": True, "loose": 0, "found": 2, "buttons": 3, "buttonRows": 1,
                        "scripts": 2, "bars": [
        {"count": 3, "tabs": [_pill(OWN, POSTBOX + "?x=a1", True), _pill(MIA, POSTBOX + "?x=a2"),
                              _pill(LEO, POSTBOX + "?x=a3")]},
        {"count": 2, "tabs": [_pill("", POSTBOX + "?x=b1", True), _pill("99+", POSTBOX + "?x=b2")]}]}
    code, said = home.run("--discover")
    assert code == 0, said
    tabs = failure_file(home)["extra"]["tabs"]
    assert tabs["why"] == "two rows of account tabs"
    assert tabs["empty_labels_in_each_row"] == [0, 1]
    assert tabs["count_labels_in_each_row"] == [0, 1]
    assert tabs["same_links_in_each_row"] == [0, 0]
    assert tabs["same_labels_in_each_row"] == [0, 0]
    assert tabs["same_classes_in_each_row"] == [1, 1]
    assert (tabs["button_links"], tabs["button_rows"], tabs["script_links"]) == (3, 1, 2)


def test_first_discovery_uses_home_with_existing_marked_row_hint(home):
    _marked_row_page(home)
    code, said = home.run("--discover")
    assert code == 0, said
    assert "One of the rows of links shows exactly one link selected" in said
    assert "read_marked_account_row" in said
    assert not home.bank.tab_gotos and not home.bank.fetched
    assert failure_file(home)["extra"]["tabs"]["why"] == "two rows of account tabs"


def test_first_discovery_uses_home_without_hint_for_refused_row(home):
    _marked_row_page(home)
    home.bank.labels_shown = [OWN, MIA, MIA]
    code, said = home.run("--discover")
    assert code == 0, said
    assert "read_marked_account_row" not in said
    assert not home.bank.tab_gotos and not home.bank.fetched


def test_first_discovery_uses_home_with_original_unknown_selection_code(home):
    three_accounts(home)
    home.bank.mark = "none"
    code, said = home.run("--discover")
    assert code == 0, said
    assert "selected cannot be told" in said
    assert failure_file(home)["extra"]["tabs"]["why"] == "selected tab not known"
    assert not home.bank.tab_gotos and not home.bank.fetched


# -- optional folder for the home account -------------------------------------

def test_named_home_folder_keeps_each_accounts_documents_apart(home):
    three_accounts(home)
    home.configure(home_account_folder=OWN)
    code, said = home.run_all()
    assert code == 0 and home.stopped is None, said
    assert {w for p, w in home.files().items() if p.startswith("Kontoauszuege/Alex Muster/")} == {
        "O1", "O3"}
    assert {w for p, w in home.files().items() if p.startswith("Steuerbescheinigungen/Alex Muster/")} == {
        "O2"}
    assert {w for p, w in home.files().items() if p.startswith("Kontoauszuege/Mia Muster/")} == {
        "M1", "M2"}
    assert {w for p, w in home.files().items() if p.startswith("Kontoauszuege/Leo Muster/")} == {
        "L1", "L2"}
    for key, rec in home.store("progress.json").items():
        if not key.startswith("@"):
            assert rec["tab"] == "" and rec["account_folder"] == OWN
    assert all(rec["account_folder"] == OWN for key, rec in
               home.store("discovery.json").items() if not key.startswith("@"))
    assert home.run_all()[0] == 0 and home.bank.fetched == []


def test_home_folder_rename_moves_only_home_files_and_keeps_history(home):
    three_accounts(home)
    assert home.run_all()[0] == 0
    before = home.files()
    held = home.held()
    record_files = [home.out / "progress.json", home.out / "discovery.json",
                    home.out / "ING Document Index.csv"]
    before_records = {p: p.read_bytes() for p in record_files}
    home.configure(home_account_folder=OWN)
    code, said = home.run("--rename")
    assert code == 0, said
    assert home.files() == before and not home.bank.fetched
    assert {p: p.read_bytes() for p in record_files} == before_records
    code, said = home.run("--rename", "--apply")
    assert code == 0, said
    expected = {}
    for path, who in before.items():
        kind, rest = path.split("/", 1)
        expected[f"{kind}/{OWN}/{rest}" if who.startswith("O") else path] = who
    assert home.files() == expected
    assert home.held() == held and not home.bank.fetched
    with record_files[-1].open(encoding="utf-8-sig", newline="") as stream:
        index = list(csv.DictReader(stream))
    assert {Path(row["PDF Full Path"]).relative_to(home.out).as_posix()
            for row in index} == set(expected)
    assert home.run("--verify")[0] == 0
    assert home.run_all()[0] == 0 and not home.bank.fetched
    assert home.files() == expected
    # Reverting the option with Rename is also possible, without downloading.
    home.configure(home_account_folder="")
    assert home.run("--rename", "--apply")[0] == 0
    assert home.files() == before and home.held() == held


def test_resume_honors_home_folder_set_after_discover(home):
    three_accounts(home)
    assert home.run("--discover")[0] == 0
    home.configure(home_account_folder=OWN)
    assert home.run("--resume")[0] == 0
    assert {w for p, w in home.files().items() if f"/{OWN}/" in p} == {"O1", "O2", "O3"}
    assert len(home.files()) == 7


def test_home_folder_collision_with_an_empty_child_is_refused(home):
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(home_account_folder=MIA.lower())
    code, said = home.run_all()
    assert home.stopped is not None, (code, said)
    assert "home_account_folder matches another account's folder" in home.why
    assert not home.files() and not home.bank.fetched


def test_home_folder_collision_with_previous_child_files_is_refused(home):
    three_accounts(home)
    assert home.run_all()[0] == 0
    before = home.files()
    home.configure(home_account_folder=MIA.lower())
    code, _ = home.run("--rename", "--apply")
    assert "home_account_folder matches another account's folder" in str(code)
    assert home.files() == before and not home.bank.fetched


@pytest.mark.parametrize("folder", ["..", "../outside", "a/b", "a\\b", " trailing ", False])
def test_bad_home_folder_stops_without_fetching(home, folder):
    home.configure(home_account_folder=folder)
    code, _ = home.run_all()
    assert "home_account_folder must be one safe folder name" in str(code)
    assert not home.bank.fetched and not home.files()


def test_home_folder_must_fit_the_path_limit(home, monkeypatch):
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(home_account_folder=OWN)
    monkeypatch.setattr(core_storage, "filing_folder",
                        lambda directory, filename, max_path_length=240: Path(directory))
    code, _ = home.run_all()
    assert code != 0 and not home.files()
    assert any("account's folder could not be used" in n for n in home.failed())


def test_setting_home_folder_does_not_move_or_fetch_an_old_file_implicitly(home):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    assert home.run_all()[0] == 0
    before, held = home.files(), home.held()
    home.configure(home_account_folder=OWN)
    home.bank.by_account[OWN]["postbox"].append(statement("O2", 2))
    assert home.run_all()[0] == 0 and home.bank.fetched == ["O2"]
    assert {p: w for p, w in home.files().items() if w == "O1"} == before
    assert {w for p, w in home.files().items() if p.startswith(f"Kontoauszuege/{OWN}/")} == {"O2"}
    assert all(home.held()[key] == who for key, who in held.items())


@pytest.mark.parametrize("folder, refused", [(MIA.lower(), True), (OWN, False)])
def test_home_folder_guard_after_minimal_history_move(home, monkeypatch, folder, refused):
    # The export keeps keys and skip fields, but neither tab nor account_folder.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "tools"))
    import migrate

    three_accounts(home)
    assert home.run_all()[0] == 0
    before = home.files()
    records = home.store("progress.json")
    minimal = {key: migrate._skip_fields(rec, "ING") for key, rec in records.items()}
    assert all("tab" not in rec and "account_folder" not in rec for rec in minimal.values())
    (home.out / "progress.json").write_text(json.dumps(minimal), encoding="utf-8")
    # Neither discovery nor the index travels with a history.
    (home.out / "discovery.json").unlink()
    (home.out / "ING Document Index.csv").unlink()
    home.configure(home_account_folder=folder)
    code, said = home.run("--rename", "--apply")
    if refused:
        assert "home_account_folder matches another account's folder" in str(code)
    else:
        assert code == 0, said
        assert home.run_all()[0] == 0 and not home.bank.fetched
    assert home.files() == before and not home.bank.fetched


def test_home_folder_alias_to_child_is_refused(home):
    three_accounts(home)
    home.configure(home_account_folder=OWN)
    kind = home.out / "Kontoauszuege"
    target = kind / MIA
    target.mkdir(parents=True)
    try:
        (kind / OWN).symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("directory links unavailable")
    code, _ = home.run_all()
    assert code != 0
    assert not {"O1", "O3"} & set(home.bank.fetched)
    assert all(whose(p.read_bytes()) in {"M1", "M2"} for p in target.glob("*.pdf"))


@pytest.mark.parametrize("new_folder", ["", "New Family"])
def test_home_folder_still_holding_pdfs_cannot_be_taken_over_by_a_child(home, new_folder):
    three_accounts(home)
    home.configure(home_account_folder="Family")
    assert home.run_all()[0] == 0
    before = home.files()
    home.configure(home_account_folder=new_folder)
    home.bank.accounts.append("Family")
    home.bank.by_account["Family"] = {"postbox": [statement("F1", 1)], "archive": []}
    code, said = home.run_all()
    assert code != 0 and "earlier home account folder" in home.why
    assert home.files() == before and not home.bank.fetched


def test_home_folder_keeps_index_only_copy_after_redownload(home):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(home_account_folder=OWN)
    assert home.run_all()[0] == 0
    assert home.run_all("--redownload")[0] == 0
    before = home.files()
    assert len(before) == 2
    assert home.run("--rename", "--apply")[0] == 0
    assert home.files() == before


def test_home_folder_rename_does_not_fall_back_to_kind_root(home, monkeypatch):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(home_account_folder=OWN)
    assert home.run_all()[0] == 0
    before = home.files()
    home.configure(home_account_folder="New Family")
    monkeypatch.setattr(renaming, "filing_folder", lambda directory, *a: Path(directory))
    code, said = home.run("--rename", "--apply")
    assert code != 0 and "destination folder could not be used" in said
    assert home.files() == before


def test_home_folder_rename_with_inaccessible_destination(home, monkeypatch):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    assert home.run_all()[0] == 0
    before = home.files()
    home.configure(home_account_folder=OWN)
    names_on_disk = renaming._names_on_disk

    def inaccessible(path):
        if Path(path).name == OWN:
            raise PermissionError("private path")
        return names_on_disk(path)

    monkeypatch.setattr(renaming, "_names_on_disk", inaccessible)
    code, said = home.run("--rename", "--apply")
    assert code != 0 and "destination folder could not be used" in said
    assert home.files() == before
    assert "private path" not in said


def test_home_folder_locked_index_keeps_records_unchanged(home, monkeypatch):
    three_accounts(home)
    assert home.run_all()[0] == 0
    before = home.files()
    record_files = [home.out / "progress.json", home.out / "discovery.json",
                    home.out / "ING Document Index.csv"]
    records = {p: p.read_bytes() for p in record_files}
    home.configure(home_account_folder=OWN)
    monkeypatch.setattr(renaming, "free_to_write", lambda path, **kw: False)
    assert home.run("--rename", "--apply")[0] == 1
    assert home.files() == before
    assert {p: p.read_bytes() for p in record_files} == records


def test_home_folder_named_like_kind_in_flat_documents_folder(home, monkeypatch):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    document_dir = home.out.parent / "Documents"
    home.configure(home_account_folder="Kontoauszuege", kind_folders=False,
                   documents_dir=str(document_dir), filename_pattern="{date} {summary} {kind}")
    assert home.run_all()[0] == 0
    with monkeypatch.context() as m:
        m.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")
        assert home.run("--rename", "--apply")[0] == 0
    assert len(list((document_dir / "Kontoauszuege").glob("*.pdf"))) == 1
    home.configure(home_account_folder="")
    assert home.run("--rename", "--apply")[0] == 0
    assert len(list(document_dir.glob("*.pdf"))) == 1
    assert not list((document_dir / "Kontoauszuege").glob("*.pdf"))


def test_home_folder_rename_refuses_alias(home):
    three_accounts(home)
    assert home.run_all()[0] == 0
    before = home.files()
    home.configure(home_account_folder=OWN)
    kind = home.out / "Kontoauszuege"
    try:
        (kind / OWN).symlink_to(kind / MIA, target_is_directory=True)
    except OSError:
        pytest.skip("directory links unavailable")
    code, said = home.run("--rename", "--apply")
    assert code != 0 and "destination folder could not be used" in said
    assert {p: w for p, w in home.files().items() if p.startswith("Kontoauszuege/")} == {
        p: w for p, w in before.items() if p.startswith("Kontoauszuege/")}


def test_home_folder_private_exception_stays_out_of_logs(home, monkeypatch, caplog):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(home_account_folder="Private Family Name")

    def denied(*a, **kw):
        raise PermissionError("Private Family Name")

    monkeypatch.setattr(docs, "unique_path", denied)
    assert home.run_all()[0] != 0
    assert any("Document download failed: PermissionError" in r.message
               for r in caplog.records)
    assert all("Private Family Name" not in r.message and r.exc_info is None
               for r in caplog.records)


def test_former_home_folder_with_nested_filename_pattern_cannot_be_taken_over(home):
    three_accounts(home)
    home.configure(home_account_folder="Family", filename_pattern="{year}/{date} {summary}")
    assert home.run_all()[0] == 0
    before = home.files()
    assert any("/Family/" in p for p in before)
    home.configure(home_account_folder="")
    home.bank.accounts.append("Family")
    home.bank.by_account["Family"] = {"postbox":[statement("F1", 1)], "archive":[]}
    code, said = home.run_all()
    assert code != 0 and not home.bank.fetched, (code, said, home.bank.fetched, home.files())

def test_rename_cannot_move_into_child_folder_known_only_from_index(home):
    three_accounts(home)
    assert home.run_all()[0] == 0
    before = home.files()
    for name in ("progress.json", "discovery.json"):
        recs = home.store(name)
        recs = {k:v for k,v in recs.items() if not (v.get("tab") == MIA or k.startswith("@"+MIA+":"))}
        (home.out / name).write_text(json.dumps(recs), encoding="utf-8")
    home.configure(home_account_folder=MIA)
    code, said = home.run("--rename", "--apply")
    assert home.files() == before, (code, said, home.files())

def test_documents_move_does_not_follow_account_alias(home, monkeypatch):
    three_accounts(home)
    home.configure(home_account_folder=OWN)
    assert home.run_all()[0] == 0
    docs_dir = home.out.parent / "Documents"
    kind = docs_dir / "Kontoauszuege"
    target = kind / MIA
    target.mkdir(parents=True)
    try:
        (kind / OWN).symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("directory links unavailable")
    home.configure(documents_dir=str(docs_dir))
    monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")
    code, said = home.run("--rename", "--apply")
    assert all(whose(p.read_bytes()) in {"M1", "M2"} for p in target.glob("*.pdf")), (code, said, list(target.glob("*.pdf")))

def test_former_home_folder_still_reserved_if_index_missing(home):
    three_accounts(home)
    home.configure(home_account_folder="Family")
    assert home.run_all()[0] == 0
    (home.out / "ING Document Index.csv").unlink()
    home.configure(home_account_folder="")
    home.bank.accounts.append("Family")
    home.bank.by_account["Family"] = {"postbox":[statement("F1", 1)], "archive":[]}
    code, said = home.run_all()
    assert code != 0 and not home.bank.fetched, (code, said, home.files())


def test_untracked_pdf_prevents_adopting_account_folder(home):
    three_accounts(home)
    home.configure(home_account_folder=OWN)
    target = home.out / "Kontoauszuege" / OWN
    target.mkdir(parents=True)
    (target / "untracked.pdf").write_bytes(b"unknown account")
    code, _ = home.run_all()
    assert code != 0
    assert not {"O1", "O3"} & set(home.bank.fetched)
    assert (target / "untracked.pdf").read_bytes() == b"unknown account"


@pytest.mark.parametrize("empty_child", [False, True])
def test_home_pattern_cannot_use_child_folder(home, empty_child):
    three_accounts(home)
    if empty_child:
        home.bank.by_account[MIA] = {"postbox": [], "archive": []}
    home.configure(owner=MIA, filename_pattern="{owner}/{date} {summary}")
    code, _ = home.run_all()
    assert code != 0
    assert not {"O1", "O2", "O3"} & set(home.bank.fetched)


def test_move_cannot_fall_back_to_kind_root(home, monkeypatch):
    three_accounts(home)
    home.configure(home_account_folder=OWN)
    assert home.run_all()[0] == 0
    before = home.files()
    target = home.out.parent / "Documents"
    home.configure(documents_dir=str(target))
    monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")
    monkeypatch.setattr(renaming, "filing_folder", lambda directory, *a: Path(directory))
    code, _ = home.run("--rename", "--apply")
    assert code != 0 and home.files() == before
    assert not list(target.rglob("*.pdf"))


def test_resume_cannot_use_pattern_folder_of_empty_child(home):
    three_accounts(home)
    home.bank.by_account[MIA] = {"postbox": [], "archive": []}
    home.configure(owner=MIA, filename_pattern="{owner}/{date} {summary}")
    assert home.run("--discover")[0] == 0
    code, said = home.run("--resume")
    assert "list_not_read" in said, (said, home.bank.fetched, home.files())
    # Only the person can change it, so they are told what to change (#308).
    assert ("puts your own documents in another account's folder. Change the file name "
            "pattern in the settings and run this again.") in said, said
    assert MIA not in said
    assert not {"O1", "O2", "O3"} & set(home.bank.fetched)


def test_rename_cannot_take_child_pdf_through_a_replaced_home_folder(home):
    three_accounts(home)
    home.configure(home_account_folder=OWN)
    assert home.run_all()[0] == 0
    kind = home.out / "Kontoauszuege"
    old = kind / OWN
    kept = home.out.parent / "Original Home PDFs"
    old.rename(kept)
    try:
        old.symlink_to(kind / MIA, target_is_directory=True)
    except OSError:
        pytest.skip("directory links unavailable")
    before = {p.name: p.read_bytes() for p in (kind / MIA).glob("*.pdf")}
    home.configure(home_account_folder="New Family")
    home.run("--rename", "--apply")
    assert {p.name: p.read_bytes() for p in (kind / MIA).glob("*.pdf")} == before
    assert not list((kind / "New Family").glob("*.pdf"))


def test_home_folder_rename_reads_past_non_text_history_values(home):
    three_accounts(home)
    assert home.run_all()[0] == 0
    before = home.files()
    # A damaged, unrelated history record must not stop renaming a real PDF.
    # No account ownership can be inferred from its non-text path.
    for name in ("progress.json", "discovery.json"):
        records = home.store(name)
        records["Unrelated:damaged"] = {"pdf_path": 17, "tab": 42}
        (home.out / name).write_text(json.dumps(records), encoding="utf-8")
    home.configure(home_account_folder=OWN)
    code, said = home.run("--rename", "--apply")
    assert code == 0, said
    assert home.files() == {
        (f"{path.split('/', 1)[0]}/{OWN}/{path.split('/', 1)[1]}"
         if who.startswith("O") else path): who for path, who in before.items()}
    for name in ("progress.json", "discovery.json"):
        assert home.store(name)["Unrelated:damaged"] == {"pdf_path": 17, "tab": 42}


# -- review of 1f7b171b: ordinary downloads, unreadable index and Unicode --------

@pytest.mark.parametrize("folder", ["", OWN])
def test_hand_saved_pdf_does_not_block_an_existing_child_folder(home, folder):
    three_accounts(home)
    home.configure(home_account_folder=folder)
    assert home.run_all()[0] == 0
    before, held = home.files(), home.held()
    previous = next(Path(p) for p, who in before.items() if who == "M1")
    # Give a hand-saved PDF the next statement's name. The ordinary naming
    # code must find a free name without changing the existing file.
    manual = home.out / previous.with_name(previous.name.replace("2026-01-28", "2026-03-28"))
    assert not manual.exists()
    manual.write_bytes(pdf_of("manual"))
    original = manual.read_bytes()
    home.bank.by_account[MIA]["postbox"].append(statement("M3", 3))
    code, said = home.run_all()
    assert code == 0 and home.stopped is None, said
    assert home.bank.fetched == ["M3"]
    assert manual.read_bytes() == original
    assert all(home.files()[p] == who for p, who in before.items())
    assert all(home.held()[key] == who for key, who in held.items())
    added = [p for p, who in home.files().items() if who == "M3"]
    assert len(added) == 1 and Path(added[0]).parent == previous.parent
    assert home.run_all()[0] == 0 and not home.bank.fetched


def test_hand_saved_pdf_in_an_ordinary_naming_pattern_folder_does_not_block_home(home):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(filename_pattern="{year}/{date} {summary}")
    assert home.run_all()[0] == 0
    previous = next(home.out.rglob("*.pdf"))
    manual = previous.with_name("hand-saved.pdf")
    manual.write_bytes(pdf_of("manual"))
    original = manual.read_bytes()
    home.bank.by_account[OWN]["postbox"].append(statement("O2", 2))
    code, said = home.run_all()
    assert code == 0 and home.bank.fetched == ["O2"], said
    assert manual.read_bytes() == original
    assert sorted(home.files().values()) == ["O1", "O2", "manual"]


def _unreadable_index(home, monkeypatch):
    index = home.out / "ING Document Index.csv"
    assert index.is_file()
    open_to_read = docs.shared_folder.open_to_read

    def denied(path, *args, **kwargs):
        if Path(path) == index:
            raise PermissionError("private index path")
        return open_to_read(path, *args, **kwargs)

    monkeypatch.setattr(docs.shared_folder, "open_to_read", denied)
    return index


@pytest.mark.parametrize("folder", ["", OWN])
@pytest.mark.parametrize("command", ["--login", "--discover"])
def test_unreadable_index_does_not_stop_login_or_discover(home, monkeypatch, folder, command):
    three_accounts(home)
    home.configure(home_account_folder=folder)
    assert home.run_all()[0] == 0
    before = home.files()
    index = _unreadable_index(home, monkeypatch)
    original = index.read_bytes()
    home.bank.by_account[MIA]["postbox"].append(statement("M3", 3))
    code, said = home.run(command)
    assert code == 0 and home.stopped is None, said
    if command == "--login":
        assert "Success: connected" in said
    else:
        assert home.listed_whole()
        assert len(home.store("discovery.json")) == 8
    assert home.files() == before and not home.bank.fetched
    assert index.read_bytes() == original
    assert "private index path" not in said


def test_unreadable_index_does_not_allow_adopting_an_unknown_home_folder(home, monkeypatch):
    three_accounts(home)
    assert home.run_all()[0] == 0
    _unreadable_index(home, monkeypatch)
    target = home.out / "Kontoauszuege" / OWN
    target.mkdir()
    manual = target / "unknown.pdf"
    manual.write_bytes(pdf_of("manual"))
    before = home.files()
    home.configure(home_account_folder=OWN)
    home.bank.by_account[OWN]["postbox"].append(statement("O4", 4))
    code, said = home.run_all()
    assert code != 0 and "account's folder could not be used" in said
    assert "O4" not in home.bank.fetched and home.files() == before


def test_unreadable_index_does_not_release_former_home_folder(home, monkeypatch):
    three_accounts(home)
    home.configure(home_account_folder="Family")
    assert home.run_all()[0] == 0
    before = home.files()
    _unreadable_index(home, monkeypatch)
    home.configure(home_account_folder="")
    home.bank.accounts.append("Family")
    home.bank.by_account["Family"] = {"postbox": [statement("F1", 1)], "archive": []}
    code, said = home.run_all()
    assert code != 0 and "earlier home account folder" in home.why
    assert home.files() == before and not home.bank.fetched


# The two spellings are distinct on many Linux filesystems but the same on
# macOS. Test the comparison itself, without requiring such a filesystem.
COMPOSED, DECOMPOSED = "Märta", "Ma\u0308rta"


@pytest.mark.parametrize("child, folder", [(COMPOSED, DECOMPOSED), (DECOMPOSED, COMPOSED)])
def test_unicode_home_folder_collision_with_child_tab_is_refused(home, child, folder):
    home.bank.accounts = [OWN, child]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.by_account[child] = {"postbox": [statement("C1", 1)], "archive": []}
    home.configure(home_account_folder=folder)
    code, said = home.run_all()
    assert code != 0 and "home_account_folder matches another account's folder" in home.why
    assert "Choose another name for it in the settings" in said
    assert not home.files() and not home.bank.fetched


def test_unicode_rename_collision_with_previous_child_files_is_refused(home):
    home.bank.accounts = [OWN, COMPOSED]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.bank.by_account[COMPOSED] = {"postbox": [statement("C1", 1)], "archive": []}
    assert home.run_all()[0] == 0
    before, held = home.files(), home.held()
    home.configure(home_account_folder=DECOMPOSED)
    code, said = home.run("--rename", "--apply")
    assert "home_account_folder matches another account's folder" in str(code), said
    assert home.files() == before and home.held() == held and not home.bank.fetched


def test_unicode_former_home_folder_cannot_be_taken_over_by_child(home):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(home_account_folder=COMPOSED)
    assert home.run_all()[0] == 0
    before = home.files()
    home.configure(home_account_folder="")
    home.bank.accounts.append(DECOMPOSED)
    home.bank.by_account[DECOMPOSED] = {"postbox": [statement("C1", 1)], "archive": []}
    code, said = home.run_all()
    assert code != 0 and "earlier home account folder" in home.why
    assert home.files() == before and not home.bank.fetched


def test_unknown_index_only_child_row_does_not_block_ordinary_download(home):
    three_accounts(home)
    assert home.run_all()[0] == 0
    before = home.files()
    # The index may survive a partial history reset. A row whose ownership
    # cannot be reconstructed is not evidence that the option was ever set.
    for name in ("progress.json", "discovery.json"):
        records = home.store(name)
        removed = [key for key, rec in records.items()
                   if rec.get("tab") == MIA and rec.get("date") == "2026-01-28"]
        assert len(removed) == 1
        del records[removed[0]]
        (home.out / name).write_text(json.dumps(records), encoding="utf-8")
    home.bank.by_account[MIA]["postbox"] = [statement("M3", 3)]
    code, said = home.run_all()
    assert code == 0 and home.bank.fetched == ["M3"], said
    assert all(home.files()[path] == who for path, who in before.items())


def test_unicode_equivalent_child_tabs_are_not_treated_as_two_folders(home):
    home.bank.accounts = [OWN, COMPOSED, DECOMPOSED]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    for child in (COMPOSED, DECOMPOSED):
        home.bank.by_account[child] = {"postbox": [statement("C1", 1)], "archive": []}
    code, said = home.run("--discover")
    assert code == 0, said
    home_only(home, said, "two account tabs carry the same name")
    assert not home.files() and not home.bank.fetched


@pytest.mark.parametrize("mode", ["1", "new"])
@pytest.mark.parametrize("same_name", [False, True])
def test_move_with_unset_home_folder_keeps_hand_saved_pattern_pdf(home, monkeypatch, mode, same_name):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1), statement("O2", 2)]
    home.configure(home_account_folder="", filename_pattern="{year}/{date} {summary}")
    assert home.run_all()[0] == 0
    before, held = home.files(), home.held()
    assert len(before) == 2
    target = home.out.parent / "Documents"
    folder = target / "Kontoauszuege" / "2026"
    folder.mkdir(parents=True)
    manual = folder / (Path(next(iter(before))).name if same_name else "manual.pdf")
    manual.write_bytes(pdf_of("manual"))
    manual_bytes = manual.read_bytes()
    home.configure(documents_dir=str(target))
    monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, mode)
    code, said = home.run("--rename", "--apply")
    assert code == 0 and not home.files(), (said, home.files())
    assert home.held() == held and not home.bank.fetched
    assert manual.read_bytes() == manual_bytes
    assert sorted(whose(p.read_bytes()) for p in target.rglob("*.pdf")) == ["O1", "O2", "manual"]


@pytest.mark.parametrize("reason", ["none", "two", "equivalent"])
@pytest.mark.parametrize("resume", [False, True])
def test_named_home_folder_refuses_unreadable_account_tabs(home, reason, resume):
    three_accounts(home)
    folder = MIA
    if reason == "equivalent":
        home.bank.accounts = [OWN, COMPOSED, DECOMPOSED]
        for child in (COMPOSED, DECOMPOSED):
            home.bank.by_account[child] = {"postbox": [statement("C1", 1)], "archive": []}
        folder = COMPOSED
    else:
        home.bank.mark = reason
    if resume:
        assert home.run("--discover")[0] == 0
        assert not home.listed_whole()
    home.configure(home_account_folder=folder)
    code, said = home.run("--resume") if resume else home.run_all()
    assert "the ing list could not be read" in said.lower() or "list_not_read" in said, (code, said)
    assert not home.files() and not home.bank.fetched
    if not resume:
        assert code != 0 and not home.listed_whole()
        assert not home.store("discovery.json")


@pytest.mark.parametrize("clear_option", [False, True])
def test_move_of_named_home_still_refuses_unknown_destination(home, monkeypatch, clear_option):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(home_account_folder=OWN)
    assert home.run_all()[0] == 0
    before, held = home.files(), home.held()
    target = home.out.parent / "Documents"
    folder = target / "Kontoauszuege" / OWN
    folder.mkdir(parents=True)
    manual = folder / "manual.pdf"
    manual.write_bytes(pdf_of("manual"))
    manual_bytes = manual.read_bytes()
    if clear_option:
        home.configure(home_account_folder="")
    home.configure(documents_dir=str(target))
    monkeypatch.setenv(renaming.MOVE_DOCUMENTS_ENV, "1")
    code, said = home.run("--rename", "--apply")
    assert code != 0 and home.files() == before and home.held() == held, said
    assert manual.read_bytes() == manual_bytes and list(target.rglob("*.pdf")) == [manual]
    assert not home.bank.fetched


def test_named_home_folder_without_account_tabs_still_files_documents(home):
    home.bank.accounts = [OWN]
    home.bank.by_account[OWN]["postbox"] = [statement("O1", 1)]
    home.configure(home_account_folder=OWN)
    code, said = home.run_all()
    assert code == 0 and home.listed_whole(), said
    assert len(home.files()) == 1 and next(iter(home.files())).startswith(f"Kontoauszuege/{OWN}/")
    assert home.bank.fetched == ["O1"]


def test_a_child_list_that_cannot_be_reloaded_stops_only_that_account(home, monkeypatch):
    home.configure(read_archive=False)
    b = home.bank
    # Newest first, so the child's list is taken before the home account's.
    b.by_account[MIA]["postbox"] = [statement("M1", 3), statement("M2", 2)]
    b.by_account[OWN]["postbox"] = [statement("O1", 1)]
    goto = b.goto

    def stay_at_callback(address, **kwargs):
        response = goto(address, **kwargs)
        if b.tab_gotos and address == b.tab_gotos[-1]:
            b.url = address
        return response

    monkeypatch.setattr(b, "goto", stay_at_callback)
    _code, said = home.run_all()

    assert sorted(home.files().values()) == ["M1", "O1"], said
    assert "Documents left in this account's list: 1." in said
    assert isinstance(home.stopped, ListNotRead), said
    assert len(b.tab_gotos) == len(set(b.tab_gotos))
    assert not home.listed_whole()


@pytest.mark.parametrize("end", [site.SessionExpired, KeyboardInterrupt])
def test_a_later_end_after_a_child_list_stopped_never_leaves_the_listing_whole(home, monkeypatch, end):
    """After one account's list stopped, a sign-out or Ctrl+C in a later
    account's list still leaves the listing noted as one that stopped
    (review)."""
    home.configure(read_archive=False)
    b = home.bank
    b.by_account[MIA]["postbox"] = [statement("M1", 3), statement("M2", 2)]
    b.by_account[OWN]["postbox"] = [statement("O1", 1)]
    goto = b.goto

    def stay_at_callback(address, **kwargs):
        response = goto(address, **kwargs)
        if b.tab_gotos and address == b.tab_gotos[-1]:
            b.url = address
        return response

    monkeypatch.setattr(b, "goto", stay_at_callback)
    activate = site.activate_guarded_download_area
    opened = []

    def ends_at_the_second_list(*args, **kwargs):
        opened.append(args[1:3])
        if len(opened) == 2:
            raise end("the session ended")
        return activate(*args, **kwargs)

    monkeypatch.setattr(site, "activate_guarded_download_area", ends_at_the_second_list)
    try:
        _code, said = home.run_all()
    except KeyboardInterrupt:
        pass
    assert len(opened) == 2
    assert sorted(home.files().values()) == ["M1"]
    assert not home.listed_whole()
