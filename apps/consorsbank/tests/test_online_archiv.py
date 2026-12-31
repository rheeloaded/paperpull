"""Consorsbank reads the Online-Archiv by the list call the page made itself,
and saves only documents the bank already shows as read (#178).

Built from MelleD's recording, whose shapes these fakes follow. Every value
here is invented, of the same length and kind as the recording's: a user of
nine digits, an owner of ten, accounts of nine, document ids of ten, ISO
days in the list call and file names of the archive's own pattern.

No browser is started. The tab is a stand-in that answers the two scripts
the app runs in it, the browser's record of the page's calls and one GET,
from a fake bank that writes down every address it is asked for.
"""
import base64
import json
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import storage  # noqa: F401  binds this provider's AppSpec
import consorsbank_docs as app_mod
import consorsbank_site as site
from paperpull_core import intake, listing, testkit
from paperpull_core.run_reporting import ListNotRead

USER = "481516234"
OWNER = "7300194825"
ACCOUNT = "520734619"
OTHER_ACCOUNT = "520734877"
ORIGIN = "https://www.consorsbank.de"
ARCHIVE = ORIGIN + "/web/Mein-Konto-und-Depot/Online-Archiv?accountNo=" + ACCOUNT
FLAGS = [("onlyUnreadDocs", "N"), ("excludeArchived", "N")]  # invented names


def list_call(account=ACCOUNT, page_no=0, page_size=2, start="2024-01-01", end="2026-11-30"):
    from urllib.parse import urlencode
    pairs = [("pageSize", str(page_size)), ("pageNo", str(page_no)),
             ("backendOwnerNumber", OWNER), ("accounts", account), *FLAGS,
             ("dateFrom", start), ("dateTo", end), ("docTypeId", "0")]
    return (ORIGIN + "/web-document-service/api/users/%s/documents/account-documents/v1?" % USER
            + urlencode(pairs))


def doc(n, name="Finanzreport", day="2026-10-31", read=True, account=ACCOUNT):
    ident = "40219384%02d" % n
    stamp = "2026-11-02T09:14:00" if read else None
    return {"docId": ident, "docName": name,
            "docFileName": "%s_Nr_%s_per%s_id%s.pdf" % (name, account, day.replace("-", ""), ident),
            "docStatus": "X", "docDate": day, "docAccountDesc": "Girokonto",
            "docReadTimestamp": stamp, "docFirstReadTimestamp": stamp,
            "postDate": day, "docEntryDate": day}


def pdf_for(d, account=ACCOUNT):
    return testkit.text_pdf(["Consorsbank Finanzreport", "Kontonummer %s" % account,
                             "Datum %s" % d["docDate"]])


class Bank:
    """The bank's two calls. `accounts` maps an account to its documents in
    list order, `pdfs` a docId to (bytes, content-disposition, status)."""

    def __init__(self, accounts, page_size=2):
        self.accounts, self.page_size = accounts, page_size
        self.asked = []
        self.pdfs = {}
        self.list_status = 200
        self.total = {}
        self.pages = None  # a list of pages to answer in place of the real ones

    def answer(self, url):
        self.asked.append(url)
        parts = urlsplit(url)
        q = dict(parse_qsl(parts.query))
        if parts.path.endswith("/account-documents/v1"):
            if self.list_status != 200:
                return {"status": self.list_status, "ct": "application/json", "cd": ""}
            docs = self.accounts[q["accounts"]]
            n, size = int(q["pageNo"]), int(q["pageSize"])
            start = (n - self.first) * size
            page = docs[start:start + size] if self.pages is None else self.pages[n - self.first]
            total = self.total.get(q["accounts"], len(docs))
            return {"status": 200, "ct": "application/json", "cd": "",
                    "json": {"size": len(page), "totalSize": total, "documents": page}}
        if parts.path.endswith("/downloads/v1"):
            data, cd, status = self.pdfs.get(q["documents"], (b"", "", 404))
            if status != 200:
                return {"status": status, "ct": "text/plain", "cd": ""}
            return {"status": 200, "ct": "application/pdf", "cd": cd,
                    "b64": base64.b64encode(data).decode("ascii")}
        raise AssertionError("asked for an address the bank does not have")

    first = 0

    def downloads(self):
        return [u for u in self.asked if "/downloads/v1" in u]


class Locator:
    def __init__(self, n=0, text=""):
        self.n, self.text = n, text

    def count(self):
        return self.n

    def inner_text(self, timeout=None):
        return self.text

    def all_inner_texts(self):
        return []

    def nth(self, i):
        return self


class Tab:
    """The browser's record of the tab's list calls holds the app's own as
    well, as a real one does, since a fetch from page.evaluate is recorded
    like the page's. `own` is the count the app keeps in the tab of the
    addresses it fetched itself."""

    def __init__(self, bank, calls, url=ARCHIVE, password=0):
        self.bank, self.calls, self.url, self.password = bank, list(calls), url, password
        self.scripts = []
        self.own = {}

    def is_closed(self):
        return False

    def title(self):
        return "Online-Archiv"

    def locator(self, selector):
        if "password" in selector:
            return Locator(self.password)
        return Locator(1, "Online-Archiv")

    def get_by_role(self, role, **k):
        return Locator(0)

    def wait_for_timeout(self, ms):
        pass

    def on(self, *a):
        pass

    def remove_listener(self, *a):
        pass

    def goto(self, url, **k):
        raise AssertionError("the app navigated")

    def evaluate(self, js, arg=None):
        self.scripts.append(js)
        if js == site._LIST_CALLS_JS:
            if "names" in js:
                return {"names": list(self.calls), "own": dict(self.own)}
            return list(self.calls)
        if "Refusing an off-host request" in js:
            url = arg["url"]
            if "/documents/account-documents/v1?" in url:
                self.calls.append(url)
                self.own[url] = self.own.get(url, 0) + 1
            return self.bank.answer(url)
        return None


def _config(tmp_path, **more):
    cfg = tmp_path / "config.json"
    data = {
        "owner": "Dana Example", "output_dir": str(tmp_path / "out"),
        "profile_dir": str(tmp_path / "profile"), "cdp_url": "http://127.0.0.1:9",
        "document_types": ["Statement", "Securities Document", "Tax Document",
                           "Other Document"],
        "default_start_date": "", "min_pdf_bytes": 2000, "max_path_length": 240,
        "delay_min_seconds": 0, "delay_max_seconds": 0, "pilot_count": 5,
    }
    data.update(more)
    cfg.write_text(json.dumps(data), encoding="utf-8")
    return cfg


@pytest.fixture(autouse=True)
def fresh_listing(monkeypatch):
    for name in ("_listing", "_summary", "_read"):
        getattr(site, name, {}).clear()
    monkeypatch.setattr(app_mod.tabs, "is_own", lambda tab: False)
    yield
    for name in ("_listing", "_summary", "_read"):
        getattr(site, name, {}).clear()


def _app(tmp_path, tab, *argv):
    args = app_mod.build_parser().parse_args([*argv, "--config", str(_config(tmp_path))])
    app = app_mod.App(args)
    app._work_page = tab
    app._cdp_mode = True
    app._context = object()
    return app


def _say(capsys):
    return " ".join(capsys.readouterr().out.split())


# -- the list ----------------------------------------------------------------------

def test_the_list_is_read_page_by_page_with_every_parameter_the_page_set():
    docs = [doc(1), doc(2, day="2026-09-30"), doc(3, day="2026-08-31")]
    bank = Bank({ACCOUNT: docs})
    rows = site.collect_documents(Tab(bank, [list_call()]))
    assert [r["item_id"] for r in rows] == [d["docId"] for d in docs]
    asked = [dict(parse_qsl(urlsplit(u).query)) for u in bank.asked]
    assert [a["pageNo"] for a in asked] == ["0", "1"]
    page_set = dict(parse_qsl(urlsplit(list_call()).query))
    for a in asked:
        assert {k: v for k, v in a.items() if k != "pageNo"} == \
            {k: v for k, v in page_set.items() if k != "pageNo"}
    assert all(u.startswith(ORIGIN + "/web-document-service/api/users/%s/" % USER)
               for u in bank.asked)
    assert {r["account"] for r in rows} == {ACCOUNT[-4:]}
    assert site.summary()["ranges"] == [(ACCOUNT[-4:], "2024-01-01", "2026-11-30")]


def test_the_walk_starts_at_the_pages_own_page_number():
    bank = Bank({ACCOUNT: [doc(1), doc(2), doc(3)]})
    bank.first = 1
    site.collect_documents(Tab(bank, [list_call(page_no=1)]))
    assert [dict(parse_qsl(urlsplit(u).query))["pageNo"] for u in bank.asked] == ["1", "2"]


def test_each_account_the_archive_has_shown_is_read_by_its_newest_call():
    bank = Bank({ACCOUNT: [doc(1)], OTHER_ACCOUNT: [doc(7, account=OTHER_ACCOUNT)]})
    calls = [list_call(start="2020-01-01"), list_call(account=OTHER_ACCOUNT), list_call()]
    rows = site.collect_documents(Tab(bank, calls))
    assert sorted(r["account"] for r in rows) == sorted([ACCOUNT[-4:], OTHER_ACCOUNT[-4:]])
    dates = {dict(parse_qsl(urlsplit(u).query))["accounts"]:
             dict(parse_qsl(urlsplit(u).query))["dateFrom"] for u in bank.asked}
    assert dates[ACCOUNT] == "2024-01-01"


def test_a_second_listing_in_the_same_tab_reads_the_whole_list_again():
    # The app's own list pages land in the tab's record. The next listing
    # still starts at the page's first page, not at the last one read.
    docs = [doc(n, day="2026-%02d-28" % (11 - n)) for n in range(1, 6)]
    bank = Bank({ACCOUNT: docs})
    tab = Tab(bank, [list_call()])
    assert len(site.collect_documents(tab)) == 5
    asked = len(bank.asked)
    assert len(site.collect_documents(tab)) == 5
    again = [dict(parse_qsl(urlsplit(u).query))["pageNo"] for u in bank.asked[asked:]]
    assert again == ["0", "1", "2"]


def test_a_listing_after_a_pilot_in_the_same_tab_is_whole(tmp_path):
    docs = [doc(n, day="2026-%02d-28" % (11 - n)) for n in range(1, 6)]
    bank = Bank({ACCOUNT: docs})
    for d in docs:
        bank.pdfs[d["docId"]] = (pdf_for(d), "", 200)
    tab = Tab(bank, [list_call()])
    app = _app(tmp_path, tab, "--pilot", "--max-docs", "1")
    app.cmd_pilot()
    site._listing.clear()
    app = _app(tmp_path, tab, "--all", "--yes")
    app.cmd_run("all")
    assert len(bank.downloads()) == 5
    assert app.stats["failed"] == 0


def test_a_person_who_paged_forward_is_read_from_the_first_page():
    docs = [doc(n, day="2026-%02d-28" % (11 - n)) for n in range(1, 6)]
    bank = Bank({ACCOUNT: docs})
    rows = site.collect_documents(Tab(bank, [list_call(page_no=0), list_call(page_no=1),
                                             list_call(page_no=2)]))
    assert len(rows) == 5
    assert [dict(parse_qsl(urlsplit(u).query))["pageNo"] for u in bank.asked] == ["0", "1", "2"]


def test_the_first_page_is_of_the_newest_calls_own_filter():
    # A page the person read under another date filter is not where the
    # newest filter's list starts.
    bank = Bank({ACCOUNT: [doc(1), doc(2), doc(3)]})
    bank.first = 1
    calls = [list_call(page_no=0, start="2020-01-01"), list_call(page_no=1),
             list_call(page_no=2)]
    site.collect_documents(Tab(bank, calls))
    asked = [dict(parse_qsl(urlsplit(u).query)) for u in bank.asked]
    assert [a["pageNo"] for a in asked] == ["1", "2"]
    assert {a["dateFrom"] for a in asked} == {"2024-01-01"}


def test_the_apps_own_list_calls_are_not_taken_for_the_pages():
    page_call = list_call()
    own_call = list_call(page_no=1)

    class Record(Tab):
        def evaluate(self, js, arg=None):
            assert js == site._LIST_CALLS_JS
            return {"names": [page_call, own_call, page_call],
                    "own": {page_call: 1, own_call: 1}}

    calls = site.list_calls(Record(Bank({}), []))
    assert [c["page_no"] for c in calls] == [0]
    assert site._calls_in(Record(Bank({}), [])) == [page_call]


def test_the_app_counts_its_own_fetches_in_the_tab():
    mark = "Symbol.for('paperpull.consorsbank.own')"
    assert mark in site._GET_JS and mark in site._LIST_CALLS_JS


@pytest.mark.parametrize("break_it, said", [
    ("repeat", "gave a page it had given already"),
    ("short", "ended before its total"),
    ("over", "more documents than its total"),
    ("total", "changed its total"),
])
def test_a_list_that_is_not_whole_stops(break_it, said):
    docs = [doc(1), doc(2), doc(3)]
    bank = Bank({ACCOUNT: docs})
    if break_it == "repeat":
        bank.pages = [docs[:2], docs[:2]]
    elif break_it == "short":
        bank.pages = [docs[:2], []]
    elif break_it == "over":
        bank.total[ACCOUNT] = 1
    elif break_it == "total":
        class Changing(Bank):
            def answer(self, url):
                res = Bank.answer(self, url)
                if len(self.asked) > 1:
                    res["json"]["totalSize"] += 1
                return res
        bank = Changing({ACCOUNT: docs})
    with pytest.raises(site.ListStopped) as stop:
        site.collect_documents(Tab(bank, [list_call()]))
    assert said in str(stop.value)


@pytest.mark.parametrize("url", [
    list_call().replace("accounts=" + ACCOUNT, "accounts=%s%%2C%s" % (ACCOUNT, OTHER_ACCOUNT)),
    list_call().replace("pageNo=0", "pageNo=0&pageNo=1"),
    list_call().replace("backendOwnerNumber=" + OWNER, "backendOwnerNumber="),
])
def test_a_list_call_of_a_shape_not_seen_stops_the_list(url):
    with pytest.raises(site.ListStopped):
        site.list_calls(Tab(Bank({}), [url]))


def test_with_no_list_call_discover_says_to_open_the_archive_and_records_nothing(tmp_path, capsys):
    tab = Tab(Bank({}), [])
    app = _app(tmp_path, tab, "--discover")
    with pytest.raises(SystemExit) as stop:
        app.cmd_discover()
    assert stop.value.code == 0
    said = _say(capsys)
    assert "open Mein Konto and then the Online-Archiv" in said
    assert not app.discovery.data
    assert listing.last(app) != listing.COMPLETE


def test_discover_says_which_accounts_and_dates_it_read(tmp_path, capsys):
    bank = Bank({ACCOUNT: [doc(1)]})
    app = _app(tmp_path, Tab(bank, [list_call()]), "--discover")
    app.cmd_discover()
    said = _say(capsys)
    assert "account ending %s, documents dated 2024-01-01 to 2026-11-30" % ACCOUNT[-4:] in said
    assert "An account whose Online-Archiv the tab has not opened is not read" in said
    assert listing.last(app) == listing.COMPLETE


# -- read and unread ------------------------------------------------------------

@pytest.mark.parametrize("first, last, state", [
    ("2026-11-02T09:14:00", "2026-11-03T10:00:00", "read"),
    (None, None, "unread"),
    ("", "", "unread"),
    ("2026-11-02T09:14:00", None, "unknown"),
    (None, "2026-11-02T09:14:00", "unknown"),
    (True, True, "unknown"),
    ("ja", "ja", "unknown"),
])
def test_read_state(first, last, state):
    assert site.read_state({site.FIRST_READ: first, site.LAST_READ: last}) == state


def test_a_row_without_either_field_is_unknown():
    assert site.read_state({"docId": "1"}) == site.UNKNOWN
    assert site.read_state({site.FIRST_READ: "2026-11-02T09:14:00"}) == site.UNKNOWN


def test_an_unread_document_is_listed_as_waiting_and_never_fetched(tmp_path, capsys):
    read, unread = doc(1), doc(2, name="Wertpapierabrechnung Kauf", day="2026-10-15", read=False)
    bank = Bank({ACCOUNT: [read, unread]})
    bank.pdfs[read["docId"]] = (pdf_for(read), 'attachment; filename="%s"' % read["docFileName"], 200)
    bank.pdfs[unread["docId"]] = (pdf_for(unread), "", 200)
    app = _app(tmp_path, Tab(bank, [list_call()]), "--all", "--yes")
    app.cmd_run("all")
    said = _say(capsys)
    assert "1 document(s) wait to be opened first in the Online-Archiv" in said
    assert site.NOT_OPENED_UNREAD in said
    fetched = [dict(parse_qsl(urlsplit(u).query))["documents"] for u in bank.downloads()]
    assert fetched == [read["docId"]]
    waiting = [r for r in app.discovery.data.values() if r["item_id"] == unread["docId"]]
    assert waiting and site.NOT_OPENED_UNREAD in waiting[0]["notes"]
    assert app.stats["failed"] == 0 and app.stats["waiting"] == 1


def test_a_document_of_an_account_the_tab_does_not_show_now_waits(tmp_path, capsys):
    mine = doc(1)
    other = doc(7, account=OTHER_ACCOUNT)
    bank = Bank({ACCOUNT: [mine], OTHER_ACCOUNT: [other]})
    bank.pdfs[other["docId"]] = (pdf_for(other, account=OTHER_ACCOUNT), "", 200)
    app = _app(tmp_path, Tab(bank, [list_call()]), "--discover")
    app.cmd_discover()
    site._listing.clear()
    app = _app(tmp_path, Tab(bank, [list_call(account=OTHER_ACCOUNT)]), "--all", "--yes")
    app.cmd_run("all")
    said = _say(capsys)
    assert site.NOT_OPENED_NOT_SHOWN in said
    fetched = [dict(parse_qsl(urlsplit(u).query))["documents"] for u in bank.downloads()]
    assert fetched == [other["docId"]]
    assert app.stats["failed"] == 0 and app.stats["waiting"] == 1
    waiting = [r for r in app.discovery.data.values() if r["item_id"] == mine["docId"]]
    assert waiting and waiting[0]["state"] != "Failed"
    assert site.NOT_OPENED_NOT_SHOWN in waiting[0]["notes"]


def test_discover_says_the_archives_own_filters_are_kept(tmp_path, capsys):
    bank = Bank({ACCOUNT: [doc(1)]})
    app = _app(tmp_path, Tab(bank, [list_call()]), "--discover")
    app.cmd_discover()
    assert "the document type and the other filters the archive tab is set to" in _say(capsys)


def test_a_pilot_is_not_spent_on_documents_that_wait(tmp_path, capsys):
    newest = doc(1, day="2026-11-30", read=False)
    older = doc(2, day="2026-10-31")
    bank = Bank({ACCOUNT: [newest, older]})
    bank.pdfs[older["docId"]] = (pdf_for(older), "", 200)
    app = _app(tmp_path, Tab(bank, [list_call()]), "--pilot", "--max-docs", "1")
    app.cmd_pilot()
    fetched = [dict(parse_qsl(urlsplit(u).query))["documents"] for u in bank.downloads()]
    assert fetched == [older["docId"]]
    assert "1 document(s) wait to be opened first" in _say(capsys)


def test_a_list_where_no_row_says_whether_it_was_read_opens_nothing(tmp_path, capsys):
    rows = [doc(1), doc(2)]
    for r in rows:
        del r["docReadTimestamp"]
    bank = Bank({ACCOUNT: rows})
    app = _app(tmp_path, Tab(bank, [list_call()]), "--discover")
    with pytest.raises(SystemExit) as stop:
        app.cmd_discover()
    assert stop.value.code == 1
    assert "did not say which documents were read" in _say(capsys)
    assert not app.discovery.data and not bank.downloads()


# -- the download and identity ------------------------------------------------

def _one_saved(tmp_path, d, data, cd, status=200):
    bank = Bank({ACCOUNT: [d]})
    bank.pdfs[d["docId"]] = (data, cd, status)
    app = _app(tmp_path, Tab(bank, [list_call()]), "--all", "--yes")
    app.cmd_run("all")
    return app, bank


def test_a_read_document_is_saved_by_its_own_direct_download(tmp_path):
    d = doc(1)
    app, bank = _one_saved(tmp_path, d, pdf_for(d), 'attachment; filename="%s"' % d["docFileName"])
    (url,) = bank.downloads()
    parts = urlsplit(url)
    assert parts.scheme == "https" and parts.netloc == "www.consorsbank.de"
    assert parts.path == "/web-document-service/api/users/%s/documents/downloads/v1" % USER
    assert parse_qsl(parts.query) == [("backendOwnerNumber", OWNER), ("documents", d["docId"])]
    (rec,) = app.progress.data.values()
    assert rec["state"] == "Completed"
    saved = list((tmp_path / "out" / "Kontoauszuege").glob("*.pdf"))
    assert len(saved) == 1 and saved[0].name.startswith("2026-10-31 Consorsbank")
    assert ACCOUNT[-4:] in saved[0].name and ACCOUNT not in saved[0].name


def test_a_long_document_id_with_periods_is_read_and_saved(tmp_path):
    # #178: an account in 0.75.0 gave every document an id of more than 64
    # letters, digits, minus, under line and period characters.
    d = doc(1)
    d["docId"] = "eyJhbGciOiJIUzI1NiJ9.eyJkb2MiOiI0MDIxOTM4NDAxIn0.Zm9v-YmFy_" + "a" * 40
    assert len(d["docId"]) > 64
    app, bank = _one_saved(tmp_path, d, pdf_for(d), 'attachment; filename="%s"' % d["docFileName"])
    (url,) = bank.downloads()
    assert ("documents", d["docId"]) in parse_qsl(urlsplit(url).query)
    (rec,) = app.progress.data.values()
    assert rec["state"] == "Completed"


def test_a_pdf_that_does_not_show_its_account_goes_to_review(tmp_path):
    d = doc(1)
    app, _ = _one_saved(tmp_path, d, pdf_for(d, account="999888777"), "")
    (rec,) = app.progress.data.values()
    assert rec["state"] == "Needs Manual Review"
    assert not list((tmp_path / "out" / "Kontoauszuege").glob("*.pdf"))
    assert list((tmp_path / "out" / "Manual Review").glob("*.pdf"))


def test_an_answer_naming_another_file_is_never_saved(tmp_path):
    d = doc(1)
    app, _ = _one_saved(tmp_path, d, pdf_for(d),
                        'attachment; filename="Finanzreport_Nr_%s_per20260930_id4021938499.pdf"'
                        % ACCOUNT)
    assert not list((tmp_path / "out").rglob("*.pdf"))
    (rec,) = app.progress.data.values()
    assert rec["state"] == "Failed"


@pytest.mark.parametrize("data, status", [(b"<html>Fehler</html>", 200), (b"", 500)])
def test_an_answer_that_is_not_a_pdf_saves_nothing(tmp_path, data, status):
    d = doc(1)
    app, _ = _one_saved(tmp_path, d, data, "", status)
    assert not list((tmp_path / "out").rglob("*.pdf"))
    assert app.stats["failed"] == 1


def test_an_answer_over_the_size_limit_is_refused_unread(tmp_path, monkeypatch):
    d = doc(1)
    monkeypatch.setattr(intake, "DOCUMENT_BYTES", 1000)
    app, _ = _one_saved(tmp_path, d, pdf_for(d), "")
    assert not list((tmp_path / "out").rglob("*.pdf"))
    assert app.stats["failed"] == 1


def test_an_answer_the_page_refused_for_its_size_saves_nothing(tmp_path):
    d = doc(1)
    bank = Bank({ACCOUNT: [d]})

    class Refusing(Tab):
        def evaluate(self, js, arg=None):
            if arg and "/downloads/v1" in arg.get("url", ""):
                assert intake.READ_MARK in js  # read within the core's limit
                raise RuntimeError("Error: %s of 1000 bytes, 5000" % intake.READ_MARK)
            return Tab.evaluate(self, js, arg)
    app = _app(tmp_path, Refusing(bank, [list_call()]), "--all", "--yes")
    app.cmd_run("all")
    assert not list((tmp_path / "out").rglob("*.pdf"))
    assert app.stats["failed"] == 1


@pytest.mark.parametrize("url", [
    "https://consorsbank.de/web-document-service/api/users/1/documents/downloads/v1",
    "https://cdn.consorsbank.de/x",
    "https://www.consorsbank.de.example.test/x",
    "http://www.consorsbank.de/x",
    "https://www.elsewhere.test/x",
])
def test_no_request_leaves_www_consorsbank_de(url):
    assert not site.is_api_url(url)
    tab = Tab(Bank({}), [])
    with pytest.raises(ValueError):
        site._get(tab, url, "application/pdf")
    assert not tab.scripts


def test_the_page_refuses_another_host_itself():
    assert "target.host !== 'www.consorsbank.de'" in site._GET_JS
    assert "redirect: 'manual'" in site._GET_JS
    assert "ppRead(r)" in site._GET_JS


def test_a_document_id_that_is_not_one_is_never_asked_for():
    with pytest.raises(ValueError):
        site.download_url({"user": USER, "owner": OWNER, "item_id": "1&documents=2"})
    with pytest.raises(ValueError):
        site.download_url({"user": "../x", "owner": OWNER, "item_id": "4021938401"})


@pytest.mark.parametrize("cd, name", [
    ('attachment; filename="a_b.pdf"', "a_b.pdf"),
    ("attachment; filename=a_b.pdf", "a_b.pdf"),
    ("attachment; filename*=UTF-8''a%20b.pdf", "a b.pdf"),
    ("inline", ""),
    ("", ""),
])
def test_the_answers_file_name(cd, name):
    assert site.file_name_of(cd) == name


# -- sign-in, Login and Resume --------------------------------------------------

def test_a_signed_out_tab_is_never_asked_anything():
    tab = Tab(Bank({}), [list_call()], url=site.URLS["login"])
    with pytest.raises(site.SessionExpired):
        site.collect_documents(tab)
    assert not tab.bank.asked
    tab = Tab(Bank({}), [list_call()], url=ARCHIVE, password=1)
    with pytest.raises(site.SessionExpired):
        site.collect_documents(tab)
    assert not tab.bank.asked


def test_a_tab_on_another_consorsbank_host_is_not_read():
    tab = Tab(Bank({}), [list_call()], url="https://login.consorsbank.de/x")
    with pytest.raises(site.SessionExpired):
        site.collect_documents(tab)
    assert not tab.bank.asked


def test_a_list_answered_as_signed_out_stops_the_run(tmp_path, capsys):
    bank = Bank({ACCOUNT: [doc(1)]})
    bank.list_status = 401
    app = _app(tmp_path, Tab(bank, [list_call()]), "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    assert "answered the list as signed out" in _say(capsys)
    assert not app.discovery.data and app.stats["session_expired"] == 1


def test_login_says_success_only_when_the_list_answers(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(app_mod.App, "close", lambda self: None)
    app = _app(tmp_path, Tab(Bank({ACCOUNT: [doc(1)]}), [list_call()]), "--login")
    app.cmd_login()
    assert "Success: connected, and Consorsbank answers" in _say(capsys)
    app = _app(tmp_path, Tab(Bank({}), []), "--login")
    app.cmd_login()
    said = _say(capsys)
    assert "Success" not in said and "open Mein Konto and then the Online-Archiv" in said.replace(
        "Open Mein Konto", "open Mein Konto")


def test_resume_carries_on_without_fetching_a_saved_document_again(tmp_path):
    docs = [doc(1), doc(2, day="2026-09-30")]
    bank = Bank({ACCOUNT: docs})
    for d in docs:
        bank.pdfs[d["docId"]] = (pdf_for(d), "", 200)
    tab = Tab(bank, [list_call()])
    app = _app(tmp_path, tab, "--pilot", "--max-docs", "1")
    app.cmd_pilot()
    assert len(bank.downloads()) == 1
    app = _app(tmp_path, tab, "--resume")
    app.cmd_resume()
    fetched = [dict(parse_qsl(urlsplit(u).query))["documents"] for u in bank.downloads()]
    assert sorted(fetched) == sorted(d["docId"] for d in docs)


def test_resume_with_nothing_listed_stops_as_a_list_not_read(tmp_path):
    app = _app(tmp_path, Tab(Bank({}), []), "--resume")
    with pytest.raises(ListNotRead):
        app.cmd_resume()


# -- what a failure file holds --------------------------------------------------

def test_a_failure_file_names_no_account_user_owner_document_or_title(tmp_path):
    d = doc(1, name="Kontoauszug Sondertilgung")
    bank = Bank({ACCOUNT: [d, doc(2)]})
    bank.pages = [[d, doc(2)], [d, doc(2)]]
    bank.total[ACCOUNT] = 3
    app = _app(tmp_path, Tab(bank, [list_call()]), "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    files = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    assert files
    text = files[0].read_text(encoding="utf-8")
    for value in (ACCOUNT, ACCOUNT[-4:], USER, OWNER, d["docId"], "Sondertilgung", "Dana"):
        assert value not in text


def test_the_advice_on_accounts_holds_if_opening_another_account_reloads_the_page(tmp_path, capsys):
    """Whether opening a second account's archive keeps the first one's list
    call in the tab is not known from the recording (#178). If it is a page
    load, only the last account opened is read, so the advice may not count
    on several accounts adding up in one tab. It says to run once for each
    account when the run names fewer than were opened."""
    app = _app(tmp_path, Tab(Bank({}), []), "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = _say(capsys)
    assert "do it for each account you want saved" not in said
    assert "run once for each account" in said
    bank = Bank({ACCOUNT: [doc(1)]})
    app = _app(tmp_path, Tab(bank, [list_call()]), "--discover")
    app.cmd_discover()
    said = _say(capsys)
    assert "If the run names fewer accounts than you opened" in said
    assert "run once for each account" in said


# -- a stopped list says which check stopped it (#178, 0.74.0) ---------------------
#
# MelleD's first run stopped at once with "the list stopped partway". The
# failure file showed one fetch of the first page, sixteen documents and a
# total, and could not say which check refused them. These tests hold that a
# failure file now names the check and the forms behind it, in words and
# counts of the app's own.

def _failure(tmp_path):
    files = list((tmp_path / "out" / "Diagnostics").glob("failure-*.json"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    return text, json.loads(text)


def _stopping_bank(how):
    docs = [doc(1), doc(2), doc(3)]
    bank = Bank({ACCOUNT: docs}, page_size=2)
    if how == "over":
        bank.total[ACCOUNT] = 1
    elif how == "millis":
        for d in docs:
            d["docDate"] = "1761868800000"
    elif how == "id":
        docs[1]["docId"] = "4021938402/v2"
    return bank


@pytest.mark.parametrize("how, stop, forms, form", [
    ("over", "more documents than total", "id_forms", "letters_and_numbers"),
    ("millis", "no readable date", "date_forms", "numbers_only"),
    ("id", "id not read", "id_forms", "other_characters"),
])
def test_a_failure_file_names_the_check_that_stopped_the_list(tmp_path, how, stop, forms, form):
    bank = _stopping_bank(how)
    app = _app(tmp_path, Tab(bank, [list_call(page_size=2)]), "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    text, report = _failure(tmp_path)
    read = report["extra"]["list_read"]
    assert read["stop"] == stop
    assert read["accounts"] == 1
    first = read["pages"][0]
    assert first["page_size"] == 2 and first["documents"] == 2 and first["page_no"] == 0
    assert first["total"] == (1 if how == "over" else 3)
    assert read[forms][form] >= 1
    assert read["read_states"]["read"] >= 1
    for value in (ACCOUNT, ACCOUNT[-4:], USER, OWNER, "4021938401", "4021938402",
                  "Finanzreport", "Dana", "2026-10-31", "1761868800000"):
        assert value not in text


def test_a_stopped_list_says_nothing_was_saved_and_what_to_send(tmp_path, capsys):
    app = _app(tmp_path, Tab(_stopping_bank("over"), [list_call(page_size=2)]), "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    said = _say(capsys)
    assert "Look at the browser window" not in said
    assert "Nothing was saved and nothing was changed at the bank" in said
    assert "could not be read whole (more documents than total)." in said
    assert "issue #178" in said


def test_the_facts_of_a_list_read_whole_name_no_stop():
    tab = Tab(_stopping_bank("over"), [list_call(page_size=2)])
    with pytest.raises(site.ListStopped):
        site.collect_documents(tab)
    assert site.last_read()["stop"] == "more documents than total"
    docs = [doc(1), doc(2), doc(3)]
    site.collect_documents(Tab(Bank({ACCOUNT: docs}), [list_call(page_size=2)]))
    read = site.last_read()
    assert read["stop"] == ""
    assert [p["new_ids"] for p in read["pages"]] == [2, 1]
    assert read["date_forms"] == {"plain_date": 3}


def test_every_list_stop_the_site_raises_names_its_kind_in_words_of_its_own():
    import ast
    from paperpull_core import failure
    tree = ast.parse(Path(site.__file__).read_text(encoding="utf-8"))
    stops = [node.exc for node in ast.walk(tree)
             if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call)
             and getattr(node.exc.func, "id", "") == "ListStopped"]
    assert len(stops) >= 12
    for call in stops:
        kind = [k.value for k in call.keywords if k.arg == "kind"]
        assert kind and isinstance(kind[0], ast.Constant), ast.unparse(call)
        assert failure._only_safe(kind[0].value) == kind[0].value
    for cls in (site.NoListCall, site.NoReadFlag):
        assert failure._only_safe(cls("x").kind) == cls("x").kind != ""


def test_every_form_name_leaves_in_a_failure_file_as_it_was_written():
    from paperpull_core import words
    forms = {site.id_form(v) for v in (None, "", "4021938401", "a" * 1025, "40/21", 7)}
    forms |= {site.date_form(v) for v in (None, "2026-10-31", "2026-10-31T09:14:00",
                                          "2026-10-31T09:14:00+01:00", "31.10.2026",
                                          "1761868800000", "Okt 2026", 1761868800000)}
    assert len(forms) == 11
    for form in forms:
        for part in form.split("_"):
            assert words.shape(part) == part, form


# -- review of 1eb34058: size, characters and lengths, and the page that stopped ----

def test_each_page_entry_keeps_the_answers_own_size_and_the_accounts_place():
    bank = Bank({ACCOUNT: [doc(1), doc(2), doc(3)],
                 OTHER_ACCOUNT: [doc(7, account=OTHER_ACCOUNT)]})
    site.collect_documents(Tab(bank, [list_call(page_size=2),
                                      list_call(account=OTHER_ACCOUNT, page_size=2)]))
    pages = site.last_read()["pages"]
    assert [(p["account"], p["page_no"], p["documents"], p["size"], p["total"]) for p in pages] \
        == [(1, 0, 2, 2, 3), (1, 1, 1, 1, 3), (2, 0, 1, 1, 1)]
    assert site.last_read()["last_page"] == pages[-1]


def test_an_answer_without_a_size_count_says_so():
    class NoSize(Bank):
        def answer(self, url):
            res = Bank.answer(self, url)
            res["json"]["size"] = "2"
            return res
    site.collect_documents(Tab(NoSize({ACCOUNT: [doc(1)]}), [list_call(page_size=2)]))
    assert site.last_read()["pages"][0]["size"] is None


def test_a_failure_file_names_the_characters_and_length_of_an_id_or_date_not_read(tmp_path):
    docs = [doc(1), doc(2), doc(3)]
    docs[0]["docId"] = "4021938402.v2:x"
    bank = Bank({ACCOUNT: docs}, page_size=2)
    app = _app(tmp_path, Tab(bank, [list_call(page_size=2)]), "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    text, report = _failure(tmp_path)
    read = report["extra"]["list_read"]
    assert read["id_characters"] == {"letters": 1, "numbers": 1, "period": 1, "colon": 1}
    assert read["id_length"] == {"eleven_to_twenty": 1}
    assert "date_characters" not in read
    assert "4021938402" not in text and ".v2" not in text


def test_a_date_of_another_form_is_described_by_its_characters():
    docs = [doc(1), doc(2)]
    for d in docs:
        d["docDate"] = "Okt/2026+x_y=z"
    with pytest.raises(site.ListStopped):
        site.collect_documents(Tab(Bank({ACCOUNT: docs}), [list_call(page_size=2)]))
    read = site.last_read()
    assert read["stop"] == "no readable date"
    assert read["date_characters"] == {"letters": 2, "numbers": 2, "forward_line": 2,
                                       "plus": 2, "under_line": 2, "double_line": 2}
    assert read["date_length"] == {"eleven_to_twenty": 2}


def test_a_failure_file_keeps_the_page_that_stopped_a_long_list(tmp_path):
    docs = [doc(n) for n in range(1, 26)]
    bank = Bank({ACCOUNT: docs}, page_size=1)
    bank.total[ACCOUNT] = 30
    app = _app(tmp_path, Tab(bank, [list_call(page_size=1)]), "--discover")
    with pytest.raises(SystemExit):
        app.cmd_discover()
    text, report = _failure(tmp_path)
    read = report["extra"]["list_read"]
    assert read["stop"] == "ended before total"
    assert len(read["pages"]) == 20
    assert read["last_page"] == {"account": 1, "page_no": 25, "page_size": 1, "documents": 0,
                                 "size": 0, "total": 30, "new_ids": 0}


def test_every_character_and_length_name_leaves_as_it_was_written():
    from paperpull_core import words
    names = {n for n, _ in site._CHARACTER_CLASSES} | {n for _, n in site._LENGTHS}
    names |= {"letters", "numbers", "other", "over_sixty_four", "last_page", "account",
              "size", "id_characters", "id_length", "date_characters", "date_length"}
    for name in names:
        for part in name.split("_"):
            assert words.shape(part) == part, name
